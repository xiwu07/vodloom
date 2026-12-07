# vodloom

把一个人的几十期直播回放，织成一套能搜、能跳、能改的本地网站。

`vodloom` = **VOD**（点播回放）+ **loom**（织机）。散着的几小时录像是一条条线，
这里做的事是把它们织成一张能查的网。

---

## 它解决什么

直播回放是最难检索的一类视频：竖屏、单人、几小时、没有字幕、分成好几个分 P。
标题只写了日期，简介是空的，拖进度条什么也看不出来。

所以只能老老实实转写一遍，再让转写稿变成可点的索引：

1. **发现** — 拉一遍某个号的作品列表，按画面尺寸把直播分成「聊天 / 游戏」两类。
   判尺寸不判标题：主播忘改直播介绍时标题是错的。
2. **取音** — 取分 P 表和时长，按 Content-Range 把音频完整落盘。
   这一步有个坑：CDN 会在整数 MiB 边界截断，文件看着有 10 MiB，实际只有 21 分钟。
3. **转写** — 切片送进 faster-whisper，逐片落盘，可随时中断续跑。
   转完拼回一条累计时间轴，再按词表纠正专名。
4. **成页** — 生成四张静态页面：期次索引、双轨总览、全量清单、逐句对照。
   对照页左边逐句、右边播放器，点一句就跳到那一刻。

全程本地，不依赖任何在线服务，产物是纯静态 HTML。

## 快速开始

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt      # Windows
# .venv/bin/pip install -r requirements.txt        # macOS / Linux

cp config.example.json config.json                 # 改成你自己的号
python classify.py                                 # 拉作品列表 + 分类
python advance.py --budget 3600                    # 转写，可反复跑，已完成会跳过
python sync_all.py                                 # 把结果同步到四个页面
python start_site.py                               # 起本地服务并打开浏览器
```

需要 `ffmpeg`。查找顺序：环境变量 `FFMPEG` → PATH → 项目 `bin/` → 剪映自带。
四步都找不到会明确报错，不会静默跳过。

首次转写会下载 whisper 模型（`large-v3-turbo` 约 1.6 GB）。
想快一点先试水，把 `config.json` 的 `asr.local_model` 改成 `small`——
代价是中文会系统性漏内容，整期能少掉四分之三，只适合「大概听听」。

## 目录

```
config.py                 配置入口（读 config.json，缺键回落默认值）
config.example.json       复制成 config.json 再改
bili_client.py            B 站接口：wbi 签名、分 P 表、音频直链、稿件列表
ffutil.py                 找 ffmpeg
sources/                  多平台适配层（base / bilibili / douyin）
classify.py               发现 + 分类 + has_transcript
fetch_pages.py            分 P 表 → pages.json
fetch_audio.py            音频下载（按 Range 校验，防截断）
advance.py                转写主循环，切片续跑
asr_cloud.py              云端粗稿通道：5 分钟切片，只要文本，几分钟看完一期
transcribers/             转写后端接口
  base.py                 Transcriber 契约 + get_transcriber() 工厂
  local.py                faster-whisper（本地 CPU）
  openai_http.py          任意 OpenAI 兼容接口
50_condense.py            逐句稿 → 60 秒粗读稿
cloud_clean.py            云端粗稿的文本清洗
cloud_split.py            长文按 300 秒切句（粗稿用）
page_map.py               累计秒 ↔ 当前 P 内秒的换算
terms_rules.py            专名纠正：错写 → 正确写法
greetings_rules.py        语气词 / 打招呼纠正
corrections_rules.py      两个规则库的聚合入口
apply_terms.py            对已转好的稿批量套规则
apply_fixes.py            按（期次, 时间点）精确写回单条修改
sync_all.py               一条命令跑完整同步链
check_health.py           质检：覆盖率 ≥92%、平均段长 ≤8 秒
make_page.py              期次索引页
make_site.py              双轨总览页
make_catalog.py           全量清单页
make_watch.py             逐期对照页（点句跳原片）
make_side_by_side.py      双轨对照页
make_source.py            源码页 + 打包
weblib.py                 页面共用组件
serve_site.py             本地服务（含改字、重建、意见箱接口）
serve_player.py           本地播放器（B站 iframe 被拦时的退路）
start_site.py             双击启动：起服务 + 开浏览器
mcp_site.py               把站点包成 MCP 接口
task_probe.py             任务看板探针
feedback.py               命令行看意见箱
web/base.css              四张页面共用样式
```

## 换一个号：改六处

所有会随账号变的字符串都在 `config.json` 里，代码只认键名。

1. **`brand` / `series` / `series_aliases`** — 账号名与系列名。页面上的标题、
   前缀剥离、期次编号都从这里推。`series_aliases` 装简写形式：
   标题里常把全名写短，两个都要认，否则短写那种会留在标题里。
2. **`bilibili.mid`** — 号的空间 ID。`fetch_pages.py` / `classify.py` 靠它拉列表。
3. **`asr.hotwords`** — 专名热词，顿号分隔。**这一项决定转写准不准**，
   留空会让所有人名、游戏名全按同音字出。怎么攒见下一节。
4. **`asr.local_model`** — `large-v3-turbo` 还是 `small`。
5. **`classify.game_words`** — 辅助分段的游戏术语，留空用内置的通用词表。
6. **`files.*`** — 四个页面的文件名。

代码里没有写死的账号名。搬到一个新号上，改完这六处就能跑。

## 词表与热词：这是最花时间的一步

自动转写对**专名**最不稳，而专名恰恰是直播内容里信息密度最高的部分。
两个机制各管一段，别混：

| 机制 | 作用位置 | 生效范围 |
|---|---|---|
| `asr.hotwords` | 送进模型的提示 | 每个 30 秒窗口都重注入 |
| `terms_rules.RULES` | 转完之后的文本替换 | 逐句替换，落盘即生效 |

**热词怎么攒**：先转三期，让模型自由发挥；把三期的 txt 并起来，对每个你确定
知道答案的词，搜它的所有错写形式。错写形式多的词（十几种以上）才是该进热词的——
模型对它们零概率猜对。只有一两种错法的词，进不进差别不大，白占 token。

**规则怎么攒**：错写唯一、不会撞正常词的放 `RULES`；错写本身是常用词的放
`CONTEXTUAL`，并写清「只在什么槽位里才改」。绝不全局替换一个同时是常用词的错写——
那等于批量制造错误。两个文件的注释里有完整判据。

## 换转写后端：这一层是接口，不是绑定

转写慢是这套东西最容易劝退人的地方。本地 CPU 跑 whisper，3 小时素材要一两个小时——
这是物理限制，改代码没用。**要快就换后端，主循环不用动一行。**

两条通道共用同一个接口，分工不同：

| 通道 | 入口 | 切片 | 产物 | 用来干什么 |
|---|---|---|---|---|
| 逐句 | `advance.py` | 10 分钟 | 句级时间码 | 做对照页、点句跳原片 |
| 粗稿 | `asr_cloud.py` | 5 分钟 | 只有文本 | 先搞清「这期讲了什么」 |

**急着看内容就先跑粗稿**，几分钟出一期；确认值得深挖再跑逐句。
这两条都在 `transcribers` 接口上，换服务商改配置就行。

内置两个后端：

| 后端 | 速度 | 成本 | 时间码 | 热词 |
|---|---|---|---|---|
| `local`（默认） | 1–4 倍速 | 电费 | 逐句精确 | 支持 |
| `openai_http` | 取决于服务商 | 按量 | 看对方返不返 | 不支持 |

`openai_http` 不是一家厂商，是**任何 OpenAI 兼容的 `/audio/transcriptions` 接口**。
Groq、OpenAI、硅基流动，以及一批国内服务都是这个形状，差别只在地址和模型名：

```json
"asr": {
  "backend": "openai_http",
  "http": {
    "base_url": "https://api.groq.com/openai/v1",
    "model": "whisper-large-v3-turbo",
    "api_key_env": "VODLOOM_ASR_KEY"
  }
}
```

key 只从环境变量读，不写进 `config.json`——那份文件常被发给别人排查问题。

### 接口契约

想接自己的服务，只需要满足一个函数：

```python
class MyBackend(Transcriber):
    name = "my_backend"
    granularity = "segment"      # 或 "chunk"
    supports_hotwords = False

    def transcribe(self, wav, duration) -> list[dict]:
        # 返回 [{"start": 0.0, "end": 3.4, "text": "..."}, ...]
        # start/end 是**这段音频内**的相对秒，不是整期累计秒
        ...
```

放在项目里任意位置，然后 `"backend": "my_module:MyBackend"`。不用改 `advance.py`。

三条约定，违反会让上层静默出错：

1. **时间戳是片段内的相对秒**。累计由 `advance.py` 按切片偏移加，后端不要自己加。
2. **不做繁简转换、不做词表纠正**。那是管线层的事；放在后端里会导致换个后端同一个词改法不一样。
3. **能力不一致要如实声明**。`granularity = "chunk"` 表示「只有整段文本、时间是按字数估的」，
   上层据此在页面上标「时间为估算」。假装能给精确时间码，比明说精度不够更坏。

实测参考：Groq 跑 `whisper-large-v3-turbo` 标称 216 倍速、$0.04/小时，
3 小时素材约 0.9 元，返回 segment 级时间戳。但**中国大陆网络可达性未经实测**，
且音频要出境——处理私人素材前先看合规要求。

## 几个判断，能省不少时间

- **先判尺寸，再判形态**。分类只看稿件原始长宽比，零流量。抽帧要几分钟一期，
  只在要确认「是不是单机位、有没有游戏画面」时才用。
- **抽 6 张代表帧就够了**。聊天直播、口播、访谈、课程这几类，代表帧看完就知道形态，
  联系表纯属浪费。
- **先抽样再全量**。超过 3 小时的素材，先抽 5 段 × 2 分钟试转，确认信息密度。
- **只认产物，不认退出码**。批处理脚本退出码 0 但结果不对的情况很常见。
  质检看 `check_health.py` 的覆盖率与平均段长，不看「生成成功」那行字。

## 已知边界

- 只处理**单人、单镜头**的录像。多人连麦要靠说话人分离，这套没做。
- 分类靠画面长宽比（竖屏 >1.5 判聊天，≤1.12 判游戏），对横屏或剪辑过的片子不成立。
- 转写质量取决于模型和热词。`small` 会简繁混出，`large-v3-turbo` 在 CPU 上约 1–4 倍速。
- 「跳原片」依赖 B 站 iframe，被浏览器拦时要退到 `serve_player.py` 本地播放。
- **抖音适配器没有实测**。`sources/douyin.py` 把接口形状写好了，但 web 接口要
  `a_bogus` 签名、不带 `sessionid` 拿不到列表、播放地址几小时过期。三条都没解决。
- 批量截图（每期三张出镜图）**不在本仓库**。`make_page.py` 读 `shots/<日期>_<BV>/1.jpg`，
  缺图会退化成灰占位块，不影响其它部分。要补的话 `ffmpeg -ss 900 -i video.mp4 -frames:v 1` 一行就够。

## 没有放进来的东西

这个仓库是**引擎**，不含任何人的数据：

- 没有一期视频、一张截图、一条转写稿
- 没有调好的词表与热词——那是从具体素材里长出来的，别人拿走也用不上
- 没有针对某类主播调过的参数配方

转写参数本身（VAD 上限、hotwords 重注入、切片长度）都在代码里，且注明了为什么这么设。
这部分不该藏：`max_speech_duration_s` 不设，遇到持续人声会单片解码十几小时，
这个坑每个用它的人都该知道。

## 许可

MIT。B 站 / 抖音的内容版权归原作者，别拿它做二次分发。

代码里对 B 站接口的调用是**逆向得到的公开接口**（含 wbi 签名）。
仅供个人整理自己有权访问的内容；拿去做批量抓取或商业分发，风险自负。
