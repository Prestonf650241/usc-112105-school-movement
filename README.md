# 校内运动机会

课表按本校分钟数列出；校历情形是校务会备选条件。资料与学校、学生无现实对应。

项目使用 Python 3.11.2 标准库。资料按来源表以 UTF-8 JSON Lines 保存，每行是一条记录。缺失值写作 `null`，其业务含义见资料约定。列名见 `data/manifest.json`，编号由各资料表原样保留。

[资料约定](docs/materials.md)说明各表的来源、时间及关联语义。

## 快速检查

```sh
python3 inspect_inputs.py
python3 -m unittest discover -s tests -v
```

## 重跑改排评估

评估只依赖标准库，建议用隔离模式运行，避免工作目录中的同名模块干扰：

```sh
python3 -I run_report.py data reports
python3 -I -m unittest discover -s tests -v
```

输出：

- `reports/results.json`：四个排期（baseline、dry_A、mix_B、shift_C）× 三个校历
  （normal、rain、staff-leave）的逐场三态机会、群组汇总、最低机会缺口、替代/挤占
  分钟、场地与人员使用量，以及整套补排包和缺口补排解；
- `reports/report.md`：校务会决策页（结论与执行建议）、方案对比、各校历下的
  场次/群组明细与备用切入清单。

## 核算口径（摘要）

- 机会三态：`observed` 已观察（场次未移动且有观察记录；零出席也是已观察事实）、
  `guaranteed` 可保证（排期可兑现但无观察）、`contingent` 待定（雨天/请假阻断）、
  `infeasible` 不可兑现（约束冲突）。
- 无观察记录既不按签到补成已参加，也不按零分钟处理；最低机会按校方提供的槽位
  分钟判定，观察确认的实际分钟单独列示。
- 同一群组同一时段只能占有一个机会；同场地换班必须满足 `turnover`；单名人员不能
  同时带两场；容量按同时段同场地联合核算。
- `substitute_for` 是有向替代边，用于替代/挤占核对；规则每周最低值只由本类别、
  不短于 `minimum_session` 的场次满足。
- locked 场次是校务会保留承诺，任何方案与补排都不得移动。
- 最低机会缺口按群组独立判定，禁止跨群组抵消。
- 备用补排按整套排期打包求解并复核：同一人员或场地的多条建议必须能同时兑现，
  求不出共享资源解的条目显式标为 unresolved，不拆成单条建议下发。

## 代码结构

- `sportopp/loader.py`：JSONL 读取、结构与引用完整性校验；
- `sportopp/engine.py`：排期构建、约束核对、三态机会与最低机会核算、方案评分；
- `sportopp/solver.py`：缺口新增场次求解与备用校历的整套打包补排；
- `sportopp/report.py`：JSON 明细与 Markdown 报告生成；
- `tests/`：资料读取测试与业务口径测试。
