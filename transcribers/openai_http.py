# -*- coding: utf-8 -*-
"""云端后端：任何 OpenAI 兼容的 /audio/transcriptions 接口。

不绑定厂商。Groq、OpenAI、硅基流动、以及一批国内服务都提供这个形状的接口，
差别只在 base_url、模型名、和「支不支持 verbose_json 的时间戳」。
配置里换三行就能换一家，代码一行不用动。

    "asr": {
      "backend": "openai_http",
      "http": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "whisper-large-v3-turbo",
        "api_key_env": "VODLOOM_ASR_KEY"
      }
    }

key 只从环境变量读，不写进 config.json——那份文件在 git 里是忽略的，
但用户很可能把它发给别人排查问题，key 不该在那里面。

**时间码的真相**：不是每个兼容接口都真的返回 segments。
返回了就按句走（granularity=segment）；没返回就退成整段（granularity=chunk），
时间按字数比例铺开，上层会在页面上标「时间为估算」。
这里宁可降级也不假装——静默给错时间比明说精度不够更坏。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from transcribers.base import Transcriber


class OpenAICompatibleHTTP(Transcriber):
    name = "openai_http"
    granularity = "segment"        # 实际会在 transcribe 里按响应降级
    supports_hotwords = False      # 这个接口没有关键词注入，只有 prompt

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self.http = self.cfg.get("http") or {}
        self._key = None

    # ── 连接参数 ──────────────────────────────────────────────────
    def _endpoint(self) -> str:
        url = (self.http.get("url") or "").strip()
        if url:
            return url
        base = (self.http.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise SystemExit(
                "openai_http 后端缺少地址。在 config.json 里填 asr.http.base_url，\n"
                "例如 https://api.groq.com/openai/v1"
            )
        return base + "/audio/transcriptions"

    def _api_key(self) -> str:
        """四级读取，顺序跟原来的 asr_cloud.py 保持一致，老配置不用改。

            环境变量（api_key_env 指定的那个） > SILICONFLOW_API_KEY
            > config.json 的 asr.api_key > 项目根目录的 .cloud_key / .sf_key

        为什么 config.json 排在环境变量后面：临时切换服务商、或者 CI 里注入时，
        不想改文件。为什么它排在那两个点文件前面：config.json 是有名字的普通 JSON，
        换机器换工具都找得到；点文件只有原来的脚本认识，人看着像不存在。
        """
        if self._key is not None:
            return self._key

        env_name = (self.http.get("api_key_env") or "VODLOOM_ASR_KEY").strip()
        key = os.environ.get(env_name, "").strip()
        if not key and env_name != "SILICONFLOW_API_KEY":
            key = os.environ.get("SILICONFLOW_API_KEY", "").strip()
        if not key:
            key = (self.cfg.get("api_key") or "").strip()
        if not key:
            root = Path(__file__).resolve().parent.parent
            for name in (".cloud_key", ".sf_key"):
                f = root / name
                try:
                    if f.exists():
                        key = f.read_text(encoding="utf-8", errors="replace").strip()
                        if key:
                            break
                except OSError:
                    continue

        if not key:
            raise SystemExit(
                "没有找到 API key。三种放法任选：\n"
                "  1) 环境变量 %s（推荐，不进任何文件）\n"
                "  2) config.json 的 asr.api_key\n"
                "  3) 项目根目录放 .cloud_key\n"
                "环境变量在 Windows 用 setx %s \"sk-...\"，改完要重开终端。"
                % (env_name, env_name)
            )
        self._key = key
        return key

    # ── 请求 ──────────────────────────────────────────────────────
    def _post(self, wav: Path, duration: float) -> dict:
        boundary = "----vodloom" + uuid.uuid4().hex
        fields = [
            # cloud_model 是旧键名，保留兼容：老 config.json 不用改也能跑
            ("model", (self.http.get("model") or self.cfg.get("cloud_model")
                       or "whisper-large-v3-turbo").strip()),
            ("response_format", "verbose_json"),
            ("language", (self.cfg.get("language") or "zh").strip()),
        ]
        # 有的服务不认这两个字段，会 400。配置里关掉即可。
        if self.http.get("request_timestamps", True):
            fields.append(("timestamp_granularities[]", "segment"))
        prompt = (self.cfg.get("prompt") or "").strip()
        if prompt:
            # 这个接口没有 hotwords，专名只能塞 prompt；而 prompt 只有 224 token，
            # 所以别把整份词表倒进去，挑最要紧的十来个。
            fields.append(("prompt", prompt))

        head = []
        for k, v in fields:
            head.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                         % (boundary, k, v)).encode("utf-8"))
        head.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; "
                     "filename=\"%s\"\r\nContent-Type: audio/wav\r\n\r\n"
                     % (boundary, wav.name)).encode("utf-8"))
        body = b"".join(head) + wav.read_bytes() + ("\r\n--%s--\r\n" % boundary).encode("utf-8")

        req = urllib.request.Request(
            self._endpoint(), data=body, method="POST",
            headers={
                "Authorization": "Bearer " + self._api_key(),
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "Accept": "application/json",
                "User-Agent": "vodloom/1.0",
            })
        timeout = int(self.http.get("timeout") or 900)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            if e.code == 413:
                raise RuntimeError("音频超过接口的大小上限，把 asr.piece_seconds 调小再跑。原始响应：%s" % detail)
            if e.code == 429:
                raise RuntimeError("被限流了（429）。降低并发或稍后再跑。原始响应：%s" % detail)
            raise RuntimeError("接口返回 %d：%s" % (e.code, detail))
        except urllib.error.URLError as e:
            raise RuntimeError("连不上接口 %s：%s" % (self._endpoint(), e.reason))

    # ── 转写 ──────────────────────────────────────────────────────
    def transcribe(self, wav, duration: float):
        data = self._post(Path(wav), duration)

        segs = data.get("segments") or []
        out = []
        for s in segs:
            text = (s.get("text") or "").strip()
            if not text:
                continue
            out.append({"start": round(float(s.get("start") or 0), 2),
                        "end": round(float(s.get("end") or 0), 2),
                        "text": text})
        if out:
            self.granularity = "segment"
            return out

        # 没给 segments：只有整段文本。按字数比例铺开，标成 chunk，
        # 让上层知道这期的时间码是估的，不是模型给的。
        text = (data.get("text") or "").strip()
        self.granularity = "chunk"
        if not text:
            return []
        return [{"start": 0.0, "end": round(float(duration or 0), 2), "text": text}]
