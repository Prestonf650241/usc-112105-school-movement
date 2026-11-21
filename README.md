# 校内运动机会

课表按本校分钟数列出；校历情形是校务会备选条件。资料与学校、学生无现实对应。

项目使用 Python 3.11.2 标准库。资料按来源表以 UTF-8 JSON Lines 保存，每行是一条记录。缺失值写作 `null`，其业务含义见资料约定。列名见 `data/manifest.json`，编号由各资料表原样保留。

[资料约定](docs/materials.md)说明各表的来源、时间及关联语义。从项目根目录可检查资料能否读取  

```sh
python3 inspect_inputs.py
python3 -m unittest discover -s tests -v
```
