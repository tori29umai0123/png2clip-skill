# Codex判定の手順

Codexが画像を見てコマ・文字・書体を判断する。推論モデルの重みは不要だが、CLIP出力用のPython依存とテンプレート、指定フォントは必要。画像編集で文字消去・レイヤー分離を行う。

1. 元画像を見て各コマの外枠をピクセル座標で測り、読順に `panels.json` へ記録する。矩形だけで表せない場合は `polygons` を追加する。ページ外・コマの重複・抜けを確認する。`web` / `manuscript` ではコマからはみ出す要素の外接範囲も確認し、必要なら `--content-bounds LEFT TOP RIGHT BOTTOM` で指定する。`manuscript` はコマの外接矩形を基本枠に収めるので、コマ外の要素を倍率決定に混ぜない。`scripts/png2clip.py prepare INPUT.png OUTPUT_DIR --panels panels.json` を実行する。`panels.json` と `--content-bounds` は入力画像の座標で、`manifest.json` は変換後の出力座標になる。
2. 各 `panel_XX/reference.png` と元画像を見て、活字・手描き文字・漫符を区別し、`inventory.json` と透過PNGを作る。手描きの描き文字・オノマトペは形を保った `1_HANDWRITING.png`、ハートや汗などの漫画符号は `1_SYMBOL.png` に分離する。背景ベースの画像編集ではコマ枠線を消し、隠れた背景とコマ外のわずかな領域を連続して描き足す。枠外部分は最終的に `PANEL_MASK` で隠すため、枠線に沿って背景を切り詰めない。隣接コマの内容は生成に含めない。吹き出しの `speech_shapes.json`、消字後の `speech_clean_page.png`、`extract-speech` も通常どおり必要。
3. 元画像を拡大して、各 `speech_shapes.json` の `ocr: false` ではない領域の活字だけを読んで `codex_text.json` に記録する。キーは `panel_01_01` のようなコマ名＋吹き出しの1始まりの順番。各領域に `direction`（`vertical`/`horizontal`）、`font_category`（`mincho`/`gothic`/`rounded`/`pop`/`other`）、文字列と各行・各縦組み列のページ座標 `bounds: [left,top,right,bottom]` を指定する。縦組みは右列から左列の順に並べる。`bounds` は対応する `text_box` 内に収める。アンチック体は `mincho`。`font_size_px` で出力画素サイズを明示できる。長い台詞は1列の字数×サイズが吹き出しの高さを超えないように調整する。文字色 `colour` と吹き出し内側の色 `background` はRGB配列で指定でき、省略時は黒と白。見えない文字や不確かな字形は創作せず確認する。
4. `scripts/png2clip.py check-fonts` でフォントを確認し、`scripts/png2clip.py build OUTPUT_DIR` を実行する。すべての文字領域が `codex_text.json` にあり、余計なキーがないことを検査する。`ocr.json` は出力される編集可能な文字レイヤーの記録。元画像と `preview.png` を比較して位置・文字・書体・吹き出しの消字を修正し、再ビルドする。

判断と検証の基準:

- 判読には利用可能な最も鮮明な元画像を使う。`web` / `manuscript` の出力座標は変換後の `source.png` に合わせ、元画像から測った座標をそのまま転記しない。
- 規則的な活字だけを `codex_text.json` に記録する。字形・配置の不揃いな手描き文字が吹き出し内にあれば、その吹き出しの `speech_shapes.json` に `ocr: false` と `text_box` を付け、文字そのものは `1_HANDWRITING.png` に置く。吹き出し外の描き文字は `speech_shapes.json` に入れない。人物の感情・動作を示す独立した漫符は `1_SYMBOL.png` に分ける。一方、記号的な表現でも背景面の装飾・図解、集中線、スピード線など画面を構成する効果は `4_BACKGROUND.png` に含める。文字のない吹き出しも `ocr: false` と内側を指す `text_box` を付け、存在しない要素やレイヤーを補わない。
- 透過層は元画像と重ね、形状、尻尾、細線、重なり、コマ境界を確認する。生成画像は細部が変わり得るため、構造検証の成功と視覚的な一致を分けて判断する。元画像の余白や地色も保持する。
- 手描き文字は単語・行全体を読み取れることを確認する。濁点・細い字画・装飾の縁まで抽出し、接する吹き出しの輪郭線・尻尾を含めず、他層の画素を混ぜない。人物と重なる文字を人物マスクの差し引きだけで消さず、字形と重なり順を元画像に合わせる。`handwriting_page.png` を拡大し、透明・白・黒の背景で欠けや混入を目視検査する。
- ウニフラッシュなどの吹き出しは中心の白地と外周の効果線を一体として抽出する。暗い画素を矩形内で丸ごと拾うと人物・背景・枠線が混ざるため、吹き出しの実際の外形と他層との境界を確認する。コマ境界やページ端に接していても枠線は `FRAME` にのみ残し、吹き出しを含む各内容層から除く。`speech_page.png` を白背景でも確認し、吹き出し以外の画素が透明か調べる。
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
