# The companion uses the standard tokenizer and POS tagger, with Python
# probability tables. Optional Paddle weights and keyword-extraction IDF
# data are unused.
from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("jieba", includes=["dict.txt"])
