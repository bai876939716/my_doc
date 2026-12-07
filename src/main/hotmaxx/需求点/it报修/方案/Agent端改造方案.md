# IT 报修 · Agent 端改造方案（怎么实现）

> 技术方案，配套产品文档 `产品文档/产品文档-1.md` 第三、四、五章和第七章对话剧本，以及 `方案/状态整体方案.md`。全链路（明道云 / data-sync / 本地库 / shopApp / App）看 [整体技术方案-详细实施.md](整体技术方案-详细实施.md)；给人看的版本是 [Agent端改造方案-汇报版.md](Agent端改造方案-汇报版.md)。2026-12-02 定的四点：**配置放技能包代码 + Agent 出一个只读配置接口**；序列号「找不到」在明道云写固定字符串「未登记」；「同一序列号 7 天内重复」提示**本期不做**；「IT报修」表已建（worksheetId `6b0e7ba9e11ea59a878c1ab7`），字段还在调，controlId 等表结构导出来后对齐。
>
> 图：IT 对话议程 [diagrams/07-IT对话议程流转图.puml](../diagrams/07-IT对话议程流转图.puml) ｜ 报修数据流向 [diagrams/02-报修数据流向图.puml](../diagrams/02-报修数据流向图.puml) ｜ 状态实现时序 [diagrams/05-状态实现时序图.puml](../diagrams/05-状态实现时序图.puml)

## 一、目标与原则

| | |
|---|---|
| 目标 | IT 单在同一个 `repair` 技能、同一张会话里走完：点卡路径多出 故障情况卡 → 自助排查卡 → 序列号卡，打字路径只多序列号卡；建单写「IT报修」表，本地记录带状态文字和序列号，结果卡显示「审核中」 |
| 硬约束 | 非 IT 类别的对话逐句不变（话术、追问顺序、卡片）；首屏卡墙只换一张卡，张数样式不变；降级（fallback）模式下 IT 照样能走完、能交单 |
| 怎么做到 | core 只加 4 个声明式能力，不写 IT 的 `if`，`tests/test_neutrality.py` 继续守着；IT 的内容、判定、映射全在技能包；新交互全是结构化手势（点选 0 LLM） |
| 不在范围 | 表单页与 shopApp 分流（产品文档 10.3 #7）；状态回传（见状态整体方案）；序列号 7 天重复提示（本期不做）；序列号拍照识别；Flutter 端实现（前端按 `输入优化/实施/前端对接/02-卡片渲染规范.md` 做，本文 3.6 给契约） |

## 二、现状（2026-12-02 核对，AgentServerCenter 本地仓 HEAD 48885fc）

| 机制 | 事实 | 位置 |
|---|---|---|
| 图结构 | intake → load_context（建会话）/ extract（打字轮，全流程唯一 LLM 调用点）/ update（点选、上传，0 LLM）→ route → ask / confirm / fallback；submit 由 `/submit` 接口注入内部手势直达 | `app/core/engine.py:1128-1159` |
| 议程 | 建会话时按声明序生成 `[s for s in slots if s.required and s.ask]`，write 一个划一个；声明序 = 问序 = 确认单序 | `engine.py:361`、`_Round.write` 179-221 |
| OnChange | 只在"改值"时跑，首填不跑；invalidates / reset_defaults / hints 都是静态清单，不能带条件 | `engine.py:187-219` |
| ask 发卡 | 按槽类型：TEXT 只发文字；MEDIA 文字 + 引导卡（清单按 `guide_tool` + `guide_from` 现值挑）；`*_confirm`（电话）；enum_card（top3 / grouped / full）；seg_card 只认字典槽 | `engine.py:921-995` |
| 手势 | text / card / enum_pick / seg_pick / upload_done + 槽位声明的 gesture（现在只有 phone）；带值手势的载荷键名 = 手势名，`use_default` = 用带出的默认值 | `engine.py:30、475-486`；`routes.py:28`（type 是写死的 Literal） |
| 点卡路径 | 点高频卡 → branch=b；值是 list 的不直填、进 `card_nominees` 走 Top3 卡；`ask_on_card_path=False` 的槽从议程剔掉 | `engine.py:450-462` |
| 提交校验 | 必填空 / 枚举不在字典 / 识别器不过 / 文本超长 / 附件超数 → 塞回议程重问 | `engine.py:1032-1068` |
| 终态 | 只有两个：出单（`meta.order`）、放弃（exit abandon）；归档表 `status` 只有 submitted / abandoned | `routes.py:164-172、279-312`；`pgstore.py:49`；`stats.py:87` |
| 降级 | fallback 节点按 `ask_on_card_path=False` 剔槽，branch=b，只认手势 | `engine.py:1104-1125` |
| 中立性 | 静态扫 core 字符串常量里的业务词 + 一个"报销"假技能包跑全程 | `tests/test_neutrality.py` |
| 转发层 | ai-middle `/agent/**` 把 body 原样透传，只加 X-Uid / X-Reporter-* 头 → 新手势、新接口不用改 Java | `provider-biz-ai-middle/.../RepairAgentService.java:78-113` |
| 本地落库 | `/app/workOrder/submitShopReportWorkOrder` 的 request 继承 WorkOrder，`BeanUtils.copyProperties` 把 `redundantJsonData` 原样落库 → Agent 在 body 顶层带这个字段即可 | `provider-base-shop-manager/.../ShopReportWorkOrder.java:42-53` |
| 建单映射 | 一组模块常量 + `settings.mdy_worksheet_id`，写死「门店报修」一张表 | `app/skills/repair/fields.py`、`tools.py:159-204` |
| 类别字面直填 | 原话唯一命中字典词就直填；词切片 = 主类名 + 细分名（去括注、按 / & 、切） | `engine.py:296-301`、`skill_contract.option_fragments` |

## 三、设计

### 3.1 槽位与议程（技能包声明，声明序即问序）

| # | 槽位 | 类型 | 进议程的条件（`active`） | 卡片 / 手势 | 备注 |
|---|---|---|---|---|---|
| 1–3 | store / reporter / date | CONTEXT | 不进议程（现状） | — | — |
| 4 | detail 故障情况 | TEXT | 打字路径恒问；点卡路径（branch=b）只在 IT 问 | 点卡路径：seg_card（常见现象 + 其他）；打字：纯文字（现状） | 原来的 `ask_on_card_path=False` 改成 `active` 表达；DefaultFill 兜底不变 |
| 5 | **fix_result 自查结果**（新） | ENUM（选项来自工具） | IT ∧ detail 是点按钮填的（`source=user_picked`）∧ 该现象配了排查步骤 | `card_tool` → fix_card；手势 seg_pick（continue / resolved） | 不必填、不进确认单、不进建单；挂着时打字按 `typing_rule` 折算 |
| 6 | category 报修类别 | ENUM | 恒问（现状） | enum_card（现状） | OnChange 加 `invalidates=["sn"]`；加 `literal_block=("手机号", "手机号码")`（见 3.7） |
| 7 | photos 现场照片 | MEDIA | 恒问（现状） | photo_guide（现状） | 拍摄清单加 电脑 / 手机 / 显示器 三个键 |
| 8 | **sn 设备序列号**（新） | TEXT | 类别是 IT | `card_tool` → sn_card；手势 `sn`（值 或 `missing:true`） | 必填；`detector=serial_no`；`llm_writable`；`allow_missing` |
| 9 | phone 联系电话 | CONTEXT | 有可用默认号不问（确认单里核对）；没号发文字要 | phone_confirm 卡下线；保留 phone 手势 / use_default（确认单改号路径）；别名去掉「手机」改「手机号」（见 3.7） |

IT 的判定：`it_devices.device_of(category 原值)`——类别以「IT设备类 - 」开头且细分在 DEVICES 里才算；不靠模型判断。

### 3.2 core 的 4 个声明式扩展

**(1) 条件槽 `Slot.active` + 议程重算**

- 声明：`active: Callable[[view], bool] | None`，None = 恒需要（现状）。只管"问不问"，不动值。view 现有 `card_mode()`，补 `branch()`、`source(name)`、`missing(name)`。
- 引擎：`_Round.flush()` 前做一次重算。对每个 `ask` 且（`required` 或声明了 `active`）的槽：`active(view)` 为真且没值（值空、且不是 `user_missing`）→ 不在议程就加进去；为假 → 从议程拿出；最后按声明序排。
- 为什么不用 OnChange：它首填不跑、清单不能带条件，而 IT 设备第一次点选就是首填。
- 值的作废仍走现有机制：category 的 `OnChange(invalidates=["sn"])` 管 IT→IT 换设备、IT→非 IT（清值，是否重问看重算）。`active` 失活只出议程、不清值——用户自己打的故障情况在 branch=b 下不会被清掉。
- 激活时值是 `system_default` 的槽清掉重问（和 reset_defaults 同口径）：卡片路径的非 IT 单在确认单改成 IT 时，系统默认的「xx，详见现场照片」会清掉、按 IT 重新问故障情况；用户自己打的不重问。

**(2) TEXT 槽的选项卡**

- 声明：TEXT 槽 `card="seg_card"` + `guide_tool` + `guide_from`（和拍摄清单同一取法：工具返回 `{键: [选项]}`，按 `guide_from` 槽的末段挑）；`ask_talk_card`（点卡路径的问句）；`other_talk`（点「其他」的回话）。
- 引擎 ask：TEXT 槽带卡且 `card_mode()` → 文字 + `seg_card {field, title, options:[{value,label}], allow_other:true}`；打字路径只发文字（现状）。
- 引擎 `_h_pick`：无字典的槽按工具给的选项清单校验；命中写入，`source="user_picked"`；值是保留值 `__other__` → 不写、说 `other_talk`、重挂卡（本轮不再叠问句）。
- 路由：`seg_pick` 的校验从"槽的 card 必须是 seg_card"改成"槽有选项来源（字典 / guide_tool / card_tool）"。

**(3) 自定义卡 `Slot.card_tool` + 会话提前结束 `Close`**

- 声明：`card_tool` = TOOLS 里的函数名，入参 view，返回卡的 data（必须含 `options: [{value,label}]` 供 `_h_pick` 校验）；`hooks` 里可挂 `Close(when=lambda rt: ..., talk="话术键")`。
- 引擎 ask：槽声明了 `card_tool` → 文字（`ask_talk`）+ `{type: 槽的 card 名, data: {field, **工具返回}}`。
- 引擎 write 后：对该槽的 `Close` 求 `when(view)`，成立 → `meta.closed="resolved"`、说 `talk`、发 `pack.cards.closed()` 的卡（result 卡带 `outcome=resolved`）、路由到 END（不再 ask / confirm）。
- 路由层：`send_message` 发现 `meta.closed` → 归档 `status="resolved"` + 清活跃索引（归档 ON CONFLICT，幂等）；之后再来消息按"会话已结束"回 42201；`create_or_resume` 对 closed 的会话不复用；`_abandon_locked` 对 closed 跳过归档。
- `_api_state`：closed → `done`（前端状态机不加新态）。GET 会话响应加 `missing: [槽位名…]`。

**(4) 显式缺失 `allow_missing` / `missing_words`**

- 声明：`allow_missing=True`（手势 `{"type":"sn","missing":true}` → 写 `value=None, source="user_missing"`，议程划掉）；`missing_words=("找不到", "不知道在哪", "没有序列号", "看不清")`。
- 引擎：提交校验对 `source=user_missing` 的必填槽放行；`_admit` 的 detector 闸不过、但原话含 `missing_words` 且该槽是议程首项或挂起目标 → 按缺失处理；规则脑（`degrade.resolve`）同样先看它，0 LLM。
- 路由：手势校验泛化——`use_default`（现状）/ `missing`（需 `allow_missing`）/ 否则按槽的 detector 校载荷值。

**顺带的小改动（都是通用能力）**

| 改动 | 用途 |
|---|---|
| `DETECTORS` 加 `serial_no`（6–40 位字母、数字、连字符全匹配） | sn 槽的准入与提交校验同一份 |
| `QuickCard.hidden` | 不渲染但可点：旧会话首屏还留着「地砖/踢脚线破损」(c_floor)，点了照常建单不 422 |
| `Slot.literal_block` | 原话含这些词时本槽不走字面直填（给「手机号」用，见 3.7） |
| `Slot.typing_rule` + `typed_goes_to` | 本槽是焦点时打字如何折算：fix_result 的"好了 / 解决了 → resolved，其他 → continue 且这句追加到 detail（截到 100 字）"；extract 节点在调模型前先跑它，和现有"规则脑快路"同一位置 |
| fallback 节点剔槽规则 | 从"`ask_on_card_path=False` 的剔"改成"没有手势、没有点选卡、没有 `card_tool` 的 TEXT 槽才剔"，IT 点卡路径的故障情况卡在降级下才不会被剔掉 |

### 3.3 几条关键路径

| 路径 | 走法 |
|---|---|
| 点卡 IT（主线） | IT 卡 → branch=b、设备 Top3 → `enum_pick` 写 category → 重算：detail 激活 → 故障情况卡 → `seg_pick` 写 detail（user_picked）→ 重算：fix_result 激活 → 排查卡 → `seg_pick` continue → 照片 → 重算：sn 激活 → 序列号卡 → 电话 → 确认单（多一行序列号）→ 提交。见 07 图 |
| 打字 IT | 原话 → detail（照抄）+ category（唯一命中直填，否则 Top3）→ 照片 → 序列号卡 → 电话 → 确认单。不出故障情况卡、排查卡（没点过具体现象，不知道给哪套步骤） |
| 排查卡挂着时打字 | `typing_rule`：含"好了 / 解决了 / 修好了 / 正常了" → resolved，会话结束；其他 → continue，这句补进故障情况，下一项照片。不走模型 |
| 确认单上 非 IT → IT | category 改值 → 重算：sn 激活且空 → 发序列号卡；detail 若是系统默认描述 → 清掉重问（带常见现象卡）；用户自己打的不动。补完回确认单 |
| 确认单上 IT → 非 IT | OnChange 清 sn；重算：sn、detail（点卡路径）失活出议程 → 直接重发确认单，序列号一行消失 |
| 确认单上 IT → IT 换设备 | OnChange 清 sn → 重发序列号卡（位置提示、怎么找按新设备） |
| 序列号格式不对 | 手势校验不过 → 说 `sn_invalid`（「看着不像序列号，请核对设备标签」）、重挂卡；仍可点「找不到，继续」 |
| 打字说"序列号找不到" | `missing_words` → 标记缺失，下一项电话 |
| 降级（fallback） | 全是结构化手势：IT 卡 → 设备 Top3 → 故障情况卡 → 排查卡 → 照片 → 序列号卡 → 确认单（默认号直接采用） → 提交，0 LLM 走完。「其他」在降级下只重挂卡（打字被拦，提示照旧） |
| 已解决，不报修 | `Close` → 终态 resolved：回「好的，这次就不建单了。问题再出现随时来报。」+ 只带「再报一单」的卡；归档 status=resolved；重进 = 新单 |

### 3.4 建单分流与落库

- **工作表档案 `FieldMap`**（dataclass）：name / worksheet_id / text_fields / date_control / photo_control / category_control / order_no_control（+ 回读别名）/ member_control / region_control / sn_control。两份：`shopReport`（现有常量原样搬进去）和 `itReport`（controlId 先占位，表 id 到了用 `dump_worksheet_fields.py` 填）。选择规则：`device_of(category)` 命中 → itReport。Nacos 加 `MDY_IT_WORKSHEET_ID`。
- **IT 行写入**：基础字段同现状；序列号写值，找不到写 `SN_MISSING_TEXT = "未登记"`（常量在 `it_devices.py`，要换文案改这一处）；「报修单状态」显式写「审核中」的选项 key（2026-12-03 实测：表单默认值对 API 建单不生效）；大区、报修人控件新表都有，照写。2026-12-04 补两个字段（测试表实测通过）：**报修时间**（日期时间控件，写建单当下的北京时间 `yyyy-MM-dd HH:mm:ss`）、**供应商**（下拉，别名 `channel`：按序列号正则 `it_devices.SUPPLIER_RULES` 首个命中，没规则 / 没命中 / 未登记 → 「不详」；规则待运维）。
- **`triggerWorkflow`** 沿用 `MDY_TRIGGER_WORKFLOW`：IT 行会触发新表「新增行」工作流（通知运维、回填门店信息，见九）。
- **结果卡**：IT 单 `status="审核中"`；非 IT 不变。
- **`_record_shop_report`**：body 顶层加 `redundantJsonData`（JSON 字串）= `{"mdyStatus":"审核中","sn":"…","snMissing":false,"device":"手机","worksheet":"itReport"}`；`shopReport.reportType` = 类别原值；`billRowId` = IT 行 rowId（状态回传按它找单，见状态整体方案）。非 IT 单 payload 不变。

### 3.5 配置与下发

- 新文件 `app/skills/repair/it_devices.py`：`DEVICES` / `device_of()` / `SYMPTOMS`（每种设备 4 个）/ `FIX`（设备 + 现象 → 步骤、约用时）/ `SN_GUIDE`（位置提示、两步文案、示意图 URL、实拍图 URL、填写框示意图、末尾那句提示）/ `SN_MISSING_TEXT` / `RESOLVED_WORDS`。和 `self_repair.py`、拍摄清单一个做法：改内容要发版。
- 新工具（`tools.py`）：`get_symptom_options`（detail 的 guide_tool）、`fix_card_payload`（card_tool）、`sn_card_payload`（card_tool）、`get_meta`（配置接口用）。
- 新接口 `GET /agent/repair/v1/meta`（走 ai-middle 转发，X-Uid 照常要）：返回 `it_categories`、`self_repair`（清单叫法 + 弹层文案）、`sn_guide`、`symptoms`。表单页用它决定什么时候带出序列号行、弹层清单、「怎么找」图文；对话页的卡里直接带同一份数据。图床 URL 由运维提供（谁传 OSS 待确认）。

### 3.6 前端契约变化（卡片 / 手势 / 状态）

| 项 | 变化 |
|---|---|
| seg_card | 新增 `title`（设备名）、`allow_other:true`。点选项 → `seg_pick`（现有手势）；点「其他」→ `seg_pick {field:"detail", value:"__other__"}`，前端画用户气泡「✎ 其他（自己描述）」，服务端回一句提示并重挂卡 |
| fix_card（新） | `{field:"fix_result", device, symptom, minutes, steps:[...], note, options:[{value:"continue",label:"没解决，继续报修"},{value:"resolved",label:"已解决，不报修"}]}`；continue 是主按钮；点选项 → `seg_pick` |
| sn_card（新） | `{field:"sn", device, location, guide:{steps:[{text, sketch, photo}], fill_sketch, not_found_text}}`。「填写序列号」弹输入框（上方 `fill_sketch`）→ `{"type":"sn","sn":"…"}`；「找不到，继续」→ `{"type":"sn","missing":true}`；「怎么找」纯前端弹窗，数据来自卡里的 `guide`（和 meta 接口同一份）；图加载失败只显示文字 |
| confirm_card | IT 多一项 `sn`：`value` 是显示文字（序列号或「未登记（待运维核对）」）、`missing:true/false`、`editable:true`；点开 = 同一个填写弹窗 → 发 sn 手势。排查结果不进确认单 |
| result 卡 | 新增 `outcome`（缺省 submitted）。`resolved` 时不建单：没有单号，只留「再报一单」按钮 |
| state | resolved → `done`；GET 会话响应新增 `missing: [...]` |
| 文档 | `02-卡片渲染规范.md` 10 种卡片 → 13 种、6 种手势 → 7 种；`apifox-openapi.json` 同步；`门店报修-AI填报-正式版.html` 补三种卡的参考实现 |

### 3.7 「手机」撞车

现象：`phone` 的 aliases 含「手机」。类别加了「IT设备类 - 手机」之后三处会误判——规则脑（字段名 + 动作词：「手机坏了要换一个」→ 判成改电话并挂起追问）、`_attested` / `_mentions`（原话含「手机」就算点名了电话）、字面直填（「手机号改成 138…」：`option_fragments` 把「手机」切出来命中 → 登记成 IT-手机）。

处理：phone 别名改成 `("电话", "手机号", "联系", "号码")`；category 加 `literal_block=("手机号", "手机号码")`；eval 补两条对抗用例（「手机充不进电」不触发改电话；「手机号改成 138…」不登记类别）。

## 四、接口契约（报文）

**seg_card（故障情况，点卡路径 IT）**

```json
{"type":"seg_card","data":{"field":"detail","title":"手机","allow_other":true,
  "options":[{"value":"碎屏 / 屏幕显示异常","label":"碎屏 / 屏幕显示异常"},
             {"value":"无法开机","label":"无法开机"},
             {"value":"充不进电、耗电快","label":"充不进电、耗电快"},
             {"value":"系统卡顿、闪退","label":"系统卡顿、闪退"}]}}
```

手势：`{"type":"seg_pick","field":"detail","value":"充不进电、耗电快"}` 或 `{"type":"seg_pick","field":"detail","value":"__other__"}`。

**fix_card（自助排查）**

```json
{"type":"fix_card","data":{"field":"fix_result","device":"手机","symptom":"充不进电、耗电快","minutes":2,
  "steps":["换一根充电线或充电头","清理充电口的灰尘，重启一次"],
  "note":"只做不拆机的检查，解决不了再报修",
  "options":[{"value":"continue","label":"没解决，继续报修"},{"value":"resolved","label":"已解决，不报修"}]}}
```

手势：`{"type":"seg_pick","field":"fix_result","value":"continue"}` / `"resolved"`。

**sn_card（序列号）**

```json
{"type":"sn_card","data":{"field":"sn","device":"电脑","location":"在机身底部的标签上",
  "guide":{"steps":[{"text":"把笔记本翻过来，看机身底部","sketch":"https://…","photo":"https://…"},
                    {"text":"找到贴在那里的标签，抄下序列号","sketch":"https://…","photo":null}],
           "fill_sketch":"https://…",
           "not_found_text":"标签脱落或看不清？关掉这个窗口，点「找不到，继续」，运维会协助核对。"}}}
```

手势：`{"type":"sn","sn":"ABC123-XY"}` 或 `{"type":"sn","missing":true}`。

**GET /agent/repair/v1/meta**（节选）

```json
{"it_categories":["IT设备类 - 电脑","IT设备类 - 手机","IT设备类 - 显示器"],
 "self_repair":{"labels":["灭火器","冷柜","仓库门/消防栓门的锁和把手"],
                "text":"下面这些不在报修范围里，需门店自行处理："},
 "sn_guide":{"电脑":{"location":"…","steps":[…],"fill_sketch":"…"},"手机":{…},"显示器":{…}},
 "symptoms":{"电脑":["…","…","…","…"],"手机":[…],"显示器":[…]}}
```

**本地落库 body 新增**（两条建单路径同一个接口，Agent 这条由 `_record_shop_report` 拼）

```json
{"redundantJsonData":"{\"mdyStatus\":\"审核中\",\"sn\":\"ABC123-XY\",\"snMissing\":false,\"device\":\"电脑\",\"worksheet\":\"itReport\"}"}
```

## 五、异常与边界

| 场景 | 处理 |
|---|---|
| 排查卡挂着时不点按钮、直接打字 | `typing_rule`：解决词 → resolved 结束；其他 → continue，这句补进故障情况。模型不参与 |
| 点了「其他」又想点常见现象 | 常见现象按钮不置灰；「其他」只重挂卡、不改状态 |
| 序列号填了但格式不对 | 手势 422（前端也会先校验）；服务端说 `sn_invalid`、重挂卡；仍可点「找不到，继续」 |
| 标记了找不到又想填 | 确认单点序列号那行 → 填写弹窗 → sn 手势覆盖 `user_missing` |
| 改类别 IT → 非 IT 时 sn 已填 | OnChange 清值，确认单不再出现这一行，建单不带 |
| 旧会话首屏还是「地砖/踢脚线破损」 | `QuickCard.hidden`：c_floor 不渲染但可点，照常建单 |
| 降级模式下走 IT | 全部结构化手势，0 LLM 走完（见 3.3） |
| 「已解决」后问题又出现 | 点「再报一单」= `POST /sessions {restart:true}`，上一轮不带过来（现有行为） |
| IT 表字段还没定 | `itReport` 档案的 controlId 是占位串；联调前必须填真值并用 `field_write_probe.py` 实测可写性，否则建单 10102 |
| 建单成功、本地落库失败 | 现状：记 skipped 不挡流程；状态回传按 rowId 找不到本地单 → warn 忽略 |
| 图加载失败 | 卡里 `guide` 的 URL 为空或加载失败只显示文字，流程不受影响 |

## 六、改动清单（按文件）

| 文件 | 改什么 | 量级 |
|---|---|---|
| `app/core/skill_contract.py` | Slot 加 `active / ask_talk_card / card_tool / allow_missing / missing_words / typing_rule / typed_goes_to / other_talk / literal_block`；新钩子 `Close`；QuickCard 加 `hidden` | 小 |
| `app/core/engine.py` | `_slot_view` 补 `branch / source / missing`；`_Round` 加议程重算；ask 节点加 TEXT 选项卡分支和 card_tool 分支；`_h_pick` 按选项校验 + `__other__` + `user_picked`；`_h_handoff` 加 missing；write 后跑 `Close`；route 加 closed → END；submit 校验放行 user_missing；fallback 剔槽规则；extract 前 `typing_rule`；`literal_hits` 看 `literal_block` | 中 |
| `app/core/degrade.py` | DETECTORS 加 `serial_no`；`resolve` 先看 `typing_rule` / `missing_words` | 小 |
| `app/api/routes.py` | IncomingMsg 加 `sn / missing` 字段、手势校验泛化、seg_pick 校验泛化；`_api_state` closed → done；`send_message` 归档 resolved；新增 `GET /meta` | 小 |
| `app/api/sessions.py` | closed 的会话不复用、不重复归档 | 小 |
| `app/core/pgstore.py` / `app/api/stats.py` | 归档 status 加 resolved；看板总数 / 每日 / 门店三处加 resolved 列 | 小 |
| `app/skills/repair/slots.py` | 加 `sn`、`fix_result`；detail 改 active + seg_card + guide；category 加 `invalidates=["sn"]`、`literal_block`；phone 别名 | 小 |
| `app/skills/repair/skill.py` | 加 c_it（值 = 三个 IT 类别），c_floor 加 hidden | 小 |
| `app/skills/repair/it_devices.py`（新） | 设备清单、常见现象、排查步骤、怎么找图文、「未登记」、解决词 | 配置 |
| `app/skills/repair/fields.py` | 改成 `FieldMap` 档案：shopReport / itReport | 小 |
| `app/skills/repair/tools.py` | 按类别选档案建单；sn 写入；`_record_shop_report` 带 redundantJsonData；IT 结果卡文案；新工具四个 | 中 |
| `app/skills/repair/cards.py` | 确认单条件加 sn 行；result 加 outcome；新 `closed()` | 小 |
| `app/skills/repair/talks.py` / `__init__.py` | 新话术键：ask_detail_it、ask_other_detail、fix_intro、resolved、ask_sn、sn_invalid；`_FLOW_TALK_KEYS` 同步 | 小 |
| `app/skills/repair/prompts.py` | `_business_rules` 加 detector + llm_writable 的规则行（序列号逐字写入、找不到不写）；加一条 IT 示例；字段清单不列不必填的 fix_result | 小 |
| `app/skills/repair/dict_sources.py` | shots 加 电脑 / 手机 / 显示器 | 小 |
| `app/config.py` + Nacos | `mdy_it_worksheet_id` | 配置 |
| `tests/` | test_engine 补 IT 剧本 A / B / B2 / B3 / C / C2 / D、改类别三种、降级 IT；test_neutrality 用假技能包跑新能力、`_FakeCards` 加 closed；test_api 新手势校验 | 中 |
| `eval/cases/` | A 组加 IT 正例；B 组加「手机」撞车两条；C 组加非 IT 逐句不变的回归 | 小 |
| `docs/`、`输入优化/实施/前端对接/` | 02-卡片渲染规范、apifox-openapi.json、正式版.html 三种卡 | 中 |

## 七、验证

1. **单测**：IT 七条剧本逐句对产品文档第七章；非 IT 剧本（现有 63 条 test_engine）不改一行断言全部通过；中立性测试在新能力下仍绿。
2. **eval**：`uv run python eval/run_eval.py --llm mock` 干跑新用例，再 `--llm real` 跑 A / B / C 三组。
3. **IT 表对齐**：拿到表 id → `MDY_WORKSHEET_ID` 临时指向新表跑 `poc/dump_worksheet_fields.py` 导 controlId → 填 `itReport` 档案 → `poc/field_write_probe.py` 逐控件实测可写性（尤其：报修类别控件类型、序列号文本、自动编号回读别名、有没有大区 / 报修人控件）。
4. **联调**（测试环境新表）：表单路径 IT 单 + 对话路径 IT 单各建一单 → 明道云新表有行、状态「审核中」、序列号正确 → 本地记录 `redundant_json_data` 有 mdyStatus / sn → 结果卡「审核中」→ App 报修记录能看到。
5. **回归**：非 IT 单走老表、payload 不变；旧会话点 c_floor 不 422；「手机充不进电」不会被当成改电话。

## 八、与产品文档的出入（待你点头后同步）

1. 第三章字段表「同一序列号 7 天内有未完结单时提示，可选继续」→ 本期不做，挪到第十二章后续规划。
2. 第三章 / 5.1 / 5.2 / 第八章 / 剧本 C 的「单上带标记」→ 写明：明道云序列号字段写「未登记」，确认单显示「未登记（待运维核对）」。
3. 5.2 / 剧本 B2「点『其他』不填内容、不回发服务端」→ 改为回发保留值 `__other__`，服务端回那句提示并重挂卡（归档完整、重进一致）。
4. 5.2 / 分支 E「换成 IT 类别会补问故障情况和序列号」→ 改为「补问序列号；故障情况只有系统默认描述时才清掉重问，用户自己打的不动」。
5. 10.3 #1 / #2 / #4 / #5 / #9 的"技术评估"→ 改为"按 Agent 端改造方案实现"，指向本文。
6. （建议，你定）剧本 B 的 Top3 卡「IT设备类 - 电脑（推荐 · 点一下才生效）」：用户点的是「电脑/手机/显示器」卡，没有推荐依据。建议问句改成「是哪种设备？点一下：」且不预选——`QuickCard` 加 `ask_talk` / `preselect` 两个可选项，默认行为不变。
7. （你定）结果卡非 IT 单的 `status` 仍是「报修单已创建（已触发派单工作流）」这种工程文案（现状），要不要顺手改成业务文案。

## 九、待确认

| 事项 | 找谁 |
|---|---|
| 「IT报修」表结构：worksheetId 已知（`6b0e7ba9e11ea59a878c1ab7`），controlId / 控件类型 / 别名要导出来对——报修类别是级联还是只列 3 项的下拉；自动编号控件及回读别名；有没有大区 / 报修人控件；三个作废控件有没有被复制进来；测试环境有没有这张表。仓库里的 appkey 已失效，要在本地用真凭据跑 `poc/dump_worksheet_fields.py` | 你 / 明道云管理员 |
| 新表「新增行」工作流要回填门店地址 / 门店属性 / 营业时间（老表靠工作流回填，API 不写） | 明道云管理员 |
| 示意图、实拍图谁传 OSS、URL 命名；实拍图照片本身（之前给错了） | 运维 / 你 |
| 常见现象清单、自助排查步骤内容与约用时 | 运维 |
| 两家供应商的序列号正则（供应商下拉建单时自动填，没规则一律「不详」；规则要同时填进 `it_devices.SUPPLIER_RULES` 和 shopApp `ItReportSupport.SUPPLIER_RULES`） | 运维 |
