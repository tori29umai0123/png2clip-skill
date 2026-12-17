# Codex判定の手順

Codexが画像を見てコマ・文字・書体を判断する。推論モデルの重みは不要だが、CLIP出力用のPython依存とテンプレート、指定フォントは必要。画像編集で文字消去・レイヤー分離を行う。

1. 元画像を見て各コマの外枠をピクセル座標で測り、読順に `panels.json` へ記録する。矩形だけで表せない場合は `polygons` を追加する。ページ外・コマの重複・抜けを確認する。`web` / `manuscript` ではコマからはみ出す要素の外接範囲も確認し、必要なら `--content-bounds LEFT TOP RIGHT BOTTOM` で指定する。`manuscript` はコマの外接矩形を基本枠に収めるので、コマ外の要素を倍率決定に混ぜない。`scripts/png2clip.py prepare INPUT.png OUTPUT_DIR --panels panels.json` を実行する。`panels.json` と `--content-bounds` は入力画像の座標で、`manifest.json` は変換後の出力座標になる。
2. 各 `panel_XX/reference.png` と元画像を見て、通常手順に従って `inventory.json` と透過PNGを作る。背景ベースの画像編集ではコマ枠線を消し、隠れた背景とコマ外のわずかな領域を連続して描き足す。枠外部分は最終的に `PANEL_MASK` で隠すため、枠線に沿って背景を切り詰めない。隣接コマの内容は生成に含めない。吹き出しの `speech_shapes.json`、文字消去後の `speech_clean_page.png`、`extract-speech` も通常どおり必要。
3. 元画像を拡大して、各 `speech_shapes.json` の `ocr: false` ではない領域の文字を読んで `codex_text.json` に記録する。キーは `panel_01_01` のようなコマ名＋吹き出しの1始まりの順番。各領域に `direction`（`vertical`/`horizontal`）、`font_category`（`mincho`/`gothic`/`rounded`/`pop`/`other`）、文字列と各行・各縦組み列のページ座標 `bounds: [left,top,right,bottom]` を指定する。縦組みは右列から左列の順に並べる。`bounds` は対応する `text_box` 内に収める。アンチック体は `mincho`。`font_size_px` で出力画素サイズを明示できる。長い台詞は1列の字数×サイズが吹き出しの高さを超えないように調整する。文字色 `colour` と吹き出し内側の色 `background` はRGB配列で指定でき、省略時は黒と白。見えない文字や不確かな字形は創作せず確認する。
4. `scripts/png2clip.py check-fonts` でフォントを確認し、`scripts/png2clip.py build OUTPUT_DIR` を実行する。すべての文字領域が `codex_text.json` にあり、余計なキーがないことを検査する。`ocr.json` は出力される編集可能な文字レイヤーの記録。元画像と `preview.png` を比較して位置・文字・書体・吹き出しの消字を修正し、再ビルドする。

判断と検証の基準:

- 判読には利用可能な最も鮮明な元画像を使う。`web` / `manuscript` の出力座標は変換後の `source.png` に合わせ、元画像から測った座標をそのまま転記しない。
- 台詞、描き文字、オノマトペは画像ごとに判別する。編集可能な文字にする領域だけ `speech_shapes.json` と `codex_text.json` に対応づけ、文字ではない形状には `ocr: false` を指定する。存在しない要素やレイヤーを補わない。
- 透過層は元画像と重ね、形状、尻尾、細線、重なり、コマ境界を確認する。生成画像は細部が変わり得るため、構造検証の成功と視覚的な一致を分けて判断する。元画像の余白や地色も保持する。
- 書字方向、列順、文字・記号、書体を元画像と照合する。文字が領域からはみ出す場合だけサイズや座標を調整し、修正のたびに再ビルドして最終版の `page.clip` と `preview.png` を確認する。

`codex_text.json` の例（座標は実際の画像に合わせて変更する）:

```json
{
  "panel_01_01": {
    "direction": "vertical",
    "font_category": "mincho",
    "font_size_px": 24,
    "colour": [0, 0, 0],
    "background": [255, 255, 255],
    "lines": [
      {"text": "こんにちは", "bounds": [320, 120, 360, 360]},
      {"text": "世界！", "bounds": [270, 120, 310, 330]}
    ]
  }
}
```

`panels.json` の例:

```json
[
  {"x": 100, "y": 100, "width": 800, "height": 500},
  {"x": 100, "y": 650, "width": 800, "height": 500}
]
```
