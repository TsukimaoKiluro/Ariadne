import io
import re

MIT = '''MIT License

Copyright (c) 2026 TsukimaoKiluro and Ariadne contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
'''

NOTICE = '''Ariadne
=======

Source repository: https://github.com/TsukimaoKiluro/Ariadne
License:          MIT (see LICENSE)

署名要求（Attribution）
-----------------------
本项目的任何分支、衍生版本、二次开发，以及任何形式的商业使用与再分发，都必须：

1. 保留本仓库的 LICENSE 与 NOTICE（不得删除、不得改成更宽松的条款）；
2. 在项目说明、产品「关于」页面、分发页面或文档中，明确注明来源仓库
   https://github.com/TsukimaoKiluro/Ariadne 以及许可协议 MIT；
3. 若修改过源码，注明「基于 Ariadne 修改」并列出主要改动。

MIT 允许闭源使用与商业使用，但不允许去掉署名与许可声明。
「Ariadne」名称与徽标不随代码授权，不得用于为衍生品背书。
'''

COMMERCIAL = '''# 商业使用与支持

本项目采用 **MIT 许可**（见 [LICENSE](LICENSE)），**商业使用是允许的、免费的**。
这一点没有隐藏条件，也不存在「商业使用需另外购买许可」的条款。

任何商业使用、分支、衍生版本只需要做一件事，见 [NOTICE](NOTICE)：

- 保留 `LICENSE` 与 `NOTICE`；
- 在说明/关于页面注明来源仓库 <https://github.com/TsukimaoKiluro/Ariadne> 与许可协议 MIT；
- 改过源码就注明「基于 Ariadne 修改」。

## 想让作者继续做下去

代码免费，时间不免费。愿意支持的话：

- 提 issue / PR：最有用的支持，尤其是把你们团队真实用起来卡住的地方说清楚。
- 赞助：金额随意，不绑定任何服务承诺；赞助**不是**许可费，不影响 MIT 授予你的权利。
- 定制与代运维：需要有人对结果负责时再谈，报价按项目和期限走，不按席位。

## 用在本公司内部

直接 `pip install` 或 `git clone` 即可，无需申请、无需报备、无需付费。

## 嵌入商业产品

可以。保留 LICENSE/NOTICE 与署名即可，你的产品本身无需开源。
'''
