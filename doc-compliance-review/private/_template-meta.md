---
owner: 使用者私有（企业名可手动补）
scope: 企业内控口径
inherits: core
created: 2026-11-30
last_revised: 2026-11-30
---

# 私有库 · 库信息（打样样板）

> **这是什么**：私有库的库信息文件。本目录下 `_template-meta.md` 与 `_template-rules.md`
> 是**打样样板**（随技能包分发，供照着填），不是生效规则；真正生效的是 `private/meta.md`
> 与 `private/rules.md`。
>
> **怎么启用**：把 `_template-*.md` 复制成**去掉 `_template-` 前缀**的同名文件，再按自己的口径改。
> 复制即生效，无需改配置；文件缺失或规则表为空时，技能自动跳过（不报错）。三件各管一段：
> `_template-meta.md` → 库信息；`_template-rules.md` → **查什么**（条款规则、评级、标准话术）；
> `_template-decision-profile.md` → **怎么判**（红线增补、让步底线，见该样板）。
>
> **优先级**：私有库 > 行业库 > 通用库。要收紧或改写通用库的某条规则，**不要动 `core/`**，
> 在 `private/rules.md` 里用 `<规则ID>@private` 覆盖即可，效果等同且不动内核。
>
> **为什么不直接放在 `private/` 根**：根目录是使用者自己的内控口径，打包分发时被整体排除
> （`pack.py` 默认剔除）；只有 `_template-` 打头的样板会随包走——**样板入包、口径不入包**。

## 字段说明

| 字段 | 填什么 |
|---|---|
| `owner` | 库的归属（企业/团队/个人）；可写「某某公司风控部」 |
| `scope` | 固定写「企业内控口径」——表明这是比通用库更严的自定底线 |
| `inherits` | 固定写 `core`：继承通用库全部规则，本库只写增量与覆盖 |
| `created` | 建库日期（`YYYY-MM-DD`） |
| `last_revised` | 最后一次改规则的日期；每改一次规则就更新它 |

## 备份与回溯

写动作前先备份（每库最多留 5 份，满则循环覆盖最旧的）：

```powershell
python scripts/guard.py backup private          # 改库前先备份
python scripts/guard.py list-backups            # 看已有备份
python scripts/guard.py restore private --pick 1  # 回溯到最新一份
```
