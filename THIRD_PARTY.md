# 第三方资源和许可

[MITNC-1.0](LICENSE.txt) 只适用于本项目的原创部分。以下资源按各自的许可单独提供，MITNC-1.0 的限制不适用于它们。

## 英文词表

[english.tsv](assets/english/english.tsv) 由 [Rime Ice](https://github.com/iDvel/rime-ice) 的公开词典生成，版权归 iDvel 和相应贡献者所有。词表的使用、修改与再分发遵循 [GNU GPL v3](packaging/licenses/rime-ice.txt)。该 TSV 是程序读取的可直接编辑的文本。2026-12-23 核验版本包含 22,233 条记录。

来源固定在提交 `da1fbe602e38f26db846fa10120ee64c2b0324c0` 的 [en.dict.yaml](https://github.com/iDvel/rime-ice/blob/da1fbe602e38f26db846fa10120ee64c2b0324c0/en_dicts/en.dict.yaml) 与 [en_ext.dict.yaml](https://github.com/iDvel/rime-ice/blob/da1fbe602e38f26db846fa10120ee64c2b0324c0/en_dicts/en_ext.dict.yaml)。按此前后顺序取词条首列，保留 3–24 个 ASCII 字母组成的词。将小写拼写作为键，重复时保留首次出现的大小写，最后按键排序。运行 [复核脚本](packaging/verify_english.py) 会下载两份公开字典，在内存中重建所有词条并与随附的词表比较。

## 中文词频

[small_zh.msgpack.gz](assets/term-frequency/small_zh.msgpack.gz) 是来自 Robyn Speer 和贡献者的 [wordfreq v3.2](https://github.com/rspeer/wordfreq/blob/v3.2/wordfreq/data/small_zh.msgpack.gz) 原始数据。数据未经修改，按 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 分发。参见[归属声明](assets/term-frequency/NOTICE.txt)和[上游说明及数据来源](assets/term-frequency/wordfreq-README.md)。

## 本机推理与打包组件

- [llama.cpp b11756](https://github.com/ggml-org/llama.cpp/releases/tag/b11756) 使用 [MIT 许可](packaging/licenses/llama.cpp.txt)。LLVM OpenMP 的许可随运行时分发。
- [jieba](https://github.com/fxsjy/jieba) 使用 [MIT 许可](packaging/licenses/jieba.txt)。Python、pypinyin、pywin32、comtypes、msgpack、setuptools 和 PyInstaller 的许可文件随 Windows 程序打包。版本见[运行依赖](requirements.txt)和[构建依赖](packaging/requirements-build.txt)。
- Windows 发行包还包含运行所需的 Microsoft Visual C++ 运行库。相应的 Microsoft 条款适用。
- GGUF 模型和微软拼音均未随项目再分发。用户可自己选择模型。可选下载的 [Qwen3.5-2B GGUF](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) 遵循其发布方的条款。
