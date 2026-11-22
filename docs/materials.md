# 校内运动机会资料约定

课表按本校分钟数列出；校历情形是校务会备选条件。资料与学校、学生无现实对应。

## groups

群组的人数、通达类型与是否可拆班。类型为通用、轮椅、需陪同。

字段 `group`, `students`, `access`, `splittable`。

## periods

工作日和本地起止分钟，结束边界不计入。记录均位于在校时段。

字段 `period`, `weekday`, `start`, `end`。

## venues

容量以学生计。turnover 为活动结束后换班占用分钟；未列入 access 的学生无法使用。

字段 `venue`, `capacity`, `access`, `turnover`, `categories`。

## staff

人员可带的群组类型和可用时段。单名陪同员不能同时服务两个不同场次。

字段 `staff`, `qualifications`, `periods`。

## bookings

当前活动课表，locked 表示已核准必须保留。groups 列出同一集体活动可以共同参加的群组。

字段 `event`, `period`, `groups`, `venue`, `category`, `staff`, `locked`。

## observations

观察人数与有确认的运动分钟。无观察记录与零出席含义不同。

字段 `observation`, `event`, `group`, `students`, `minutes`。

## scenarios

列出校历情形下不可用的场地或人员及对应时段。正常班表无禁用。

字段 `scenario`, `row`, `unavailable_kind`, `unavailable`, `periods`。

## alternatives

每组计划以缺省课表为底，只替换同组计划列出的原场次。还可提出在现有时段和场地中具体兑现的替代安排。

字段 `plan`, `event`, `period`, `venue`, `category`, `staff`。

## opportunity

最低值是每生该类别分钟数，minimum_session 为该运动类别的最低连续时长。可替代方向见 substitute_for。优先保护最少机会群组的增量，再比较被移动课次。

核算解释（项目实现口径）：

- 每周最低值只由本类别、单场不短于 minimum_session 的场次满足；substitute_for
  是“规则类别 → 可替代类别”的有向边，用于替代/挤占核对，所列类别不反向计入
  本规则达标分钟。
- 最低机会按校方提供的机会槽位分钟判定；课堂观察确认的实际出席分钟单独列示。
  无观察记录与零出席含义不同：前者状态为“可保证”，后者状态为“已观察、实际 0”，
  两者都不按零机会处理。
- 缺口按群组独立计算，不允许用其他群组的增量抵消。

字段 `rule`, `group`, `category`, `weekly_minimum`, `minimum_session`, `substitute_for`。
