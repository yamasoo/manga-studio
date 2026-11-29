# c2t/data

- `zh_words.txt.gz`：嵌字斷行用的常用詞表（2～4 字，約 15 萬詞，繁簡都有）。
  由 [jieba](https://github.com/fxsjy/jieba)（MIT License）0.42.1 的 `dict.txt` 取出詞頻最高的 6 萬個詞與全部四字成語，
  再用 OpenCC（s2twp）轉出繁體版本合併而成。只用來判斷「在這裡換行會不會把一個詞拆開」。
