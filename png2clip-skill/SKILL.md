---
name: png2clip
description: 漫画ページ画像をCodexの目と画像編集でコマごとに透過レイヤーへ分解し、UIを使わず編集可能なCLIPにする。
---

# PNG2CLIP レイヤー分解

## 原稿サイズ
`prepare` の `--mode` で出力キャンバスを選ぶ。省略時の `original` は入力と同じピクセル寸法・配置（350 dpi）。`web` は全コマとコマからはみ出す要素の外接範囲を基準に切り抜き、縮小後に四辺約5 pxだけ残して `--web-max-width`（既定1080 px）と `--web-max-height`（既定1920 px）に収める。拡大せず、72 dpi。`manuscript` は全コマを縦横比を保って基本枠内に収め、クリスタのネイティブ原稿設定へ仕上がり線・裁ち落とし線・トンボを記録する。既定の `B5-mono` はA4原稿用紙、B5仕上がり、5 mm塗り足し、149×219 mm基本枠、600 dpi。ほかにA4/A5/A6/B4/B5/B6 の `-mono`（600 dpi）と `-color`（350 dpi）、`commercial-3mm` / `commercial-5mm`（220×310 mm仕上がり・600 dpi）も選べる。用紙・仕上がり・基本枠はプリセットごとに別々の寸法を使い、`--paper-size-mm WIDTH HEIGHT` / `--trim-size-mm WIDTH HEIGHT` / `--inner-size-mm WIDTH HEIGHT` / `--bleed-mm MM` で個別に変更できる。各プリセット値はリポジトリの `README.md` を確認する。はみ出し要素がある場合は `--content-bounds LEFT TOP RIGHT BOTTOM` を指定して保持する。`web` ではこの範囲も切り抜き基準、`manuscript` では倍率はコマだけで決める。`--margin` は参照画像用で用紙範囲を広げない。元画像は非原寸モードで `source_original.png` に保存され、コマ座標・参照画像・OCR・CLIPの寸法とDPIは変換後のキャンバスに合わせる。`--panels`、`--content-bounds`、`--margin` は入力画像上の座標・ピクセル数で指定する。`guides.png` は確認用にラスタ化する別画像で、CLIP内にはガイド用ラスターレイヤーを作らない。印刷所指定のテンプレートを要確認。

用紙色は元コードの解析を引き継ぎ、既定の `--paper-color auto` でコマ外が主に透明なら白、それ以外なら白・黒・グレースケールのグラデーションを判定する。コマ内だけの透過では白と決めつけない。誤判定時は `--paper-color white` / `black` / `#RRGGBB` を指定する。用紙レイヤーとプレビューで色を一致させる。

用紙色解析とCLIP書き出しコードは `vendor/png2clip/` に、空のCLIP雛形は `assets/emptyimage.clip` に同梱済み。別途 `clipparse` は不要。フォント本体は含まない。フォントは `vendor/png2clip/fonts.ini` で設定する。`E:\png2clip` の存在は不要。Web UI は起動しない。Python の依存パッケージは `requirements.txt` を参照する。作業前に `scripts/png2clip.py check-deps` で同梱ファイルを確認する。元画像は `OUTPUT_DIR/source.png` に複製される。

## Codex判定

[Codex判定の手順](references/codex-mode.md) を読む。Codexが画像を目視して `panels.json`、`inventory.json`、`speech_shapes.json`、`codex_text.json` を作る。`prepare --panels` と `build` を使う。コマ検出・OCR・書体判定のローカルモデルはこのブランチでは使わない。フォントファイルとPython依存は必要。文字の曖昧な箇所は推測せずユーザーに確認する。

## 手順

最初に `scripts/png2clip.py check-fonts` を実行し、`fonts.ini` で指定した5書体が利用可能か確認する。不足があれば勝手に代替・ダウンロードせず、ユーザーにインストールを勧めるか、使用したい既存フォントを指定してもらう。`vendor/png2clip/fonts.ini` の該当項目をファイル名または絶対パスに変更して再確認する。Windows ではユーザー別インストール先とシステムのフォントフォルダも検索する。アンチック体は `mincho` として扱う。

1. 元画像を見て読順にコマ座標を `panels.json` に記録する。`scripts/png2clip.py prepare INPUT.png OUTPUT_DIR --panels panels.json` で参照画像を作る。JSON はページ座標の `[{"x":0,"y":0,"width":100,"height":100,"polygons":[[[0,0],[100,0],[100,100],[0,100]]]}]`。`polygons` は省略できる。
2. エージェントがページ全体と各 `panel_XX/reference.png` を `view_image` で見て、**コマごとに要素を1個ずつ数える**。`inventory.json` の各コマの `elements` に要素名を列挙し、確認後に `reviewed` を `true` にする。`reference.png` の余白に写った隣のコマの要素は数えない。境界や重なりが曖昧なら元ページとコマ多角形を照合する。推測で全4層を埋めない。
3. 要素が1個以上あるカテゴリだけ、Codex の組み込み画像編集 `image_gen` を使い、同じ構図・縦横比の透過PNGを作る。プロンプトにはその層の列挙した要素と個数を入れ、他のカテゴリの要素を含めない。複数の要素が重なる場合は、必要に応じて個別に抽出・修正してから統合する。画像編集結果は `scripts/png2clip.py import-layer OUTPUT_DIR PANEL_NUMBER LAYER_NAME GENERATED.png` で取り込む。寸法が違い、縦横比の差が2%以内なら `--resize` で合わせてから画像を確認する。位置がずれていれば再編集する。
   吹き出しは後述の「編集可能な文字」手順を優先し、文字入り画像をそのまま取り込まない。吹き出し形状の数は `inventory.json` の吹き出し層の要素数と合わせる。
4. `1_SPEECH_BALLOONS.png` = 文字を消した吹き出し・漫符、CLIPの同層直上 = 編集可能な文字、`2_FOREGROUND.png` = 独立した前景物体、`3_CHARACTERS.png` = 主体人物・所持品・騎乗動物・乗り物、`4_BACKGROUND.png` = 背景・モブ・集中線・スピード線。所持品・騎乗物は関連する主体と同じ層に置き、数えるときは別要素として記録する。背景の場面は1要素、独立したモブや効果線のまとまりは別要素として記録する。要素のない層はファイルを作らない。透明な余白を保ち、前景と人物の境界、細い線を参照と照合する。背景ベースを生成する際は、元画像のコマ枠線を取り除き、人物・吹き出しに隠れた背景を補完する。さらにコマ境界の外側へ枠線幅より少し広く（出力解像度で数～十数px程度）自然につながる背景をアウトペイントする。隣のコマやコマ間の絵を混ぜず、元のページ座標に合わせて配置する。コマ外の生成部分は `PANEL_MASK` で隠し、枠線は `FRAME` だけで描く。
5. 背景層は人物や吹き出しに隠れた部分を自然につなげる。編集時は元のコマ画像を参照し、構図、線画、文字を維持するよう指定する。各層のアルファは実際の透明度を持つこと。被写体がコマ枠を越える場合、`reference.png` に含まれる余白まで被写体を残す。
6. `scripts/png2clip.py build OUTPUT_DIR` を実行する。`inventory.json` の件数とPNGの有無、寸法・RGBA・配置を検査し、`page.clip`、`preview.png`、`build.json` を書く。比較用に、全コマの吹き出し層だけを重ねた `speech_page.png`、人物層だけの `characters_page.png`、背景層だけの `background_page.png` も同じ出力フォルダへ保存する。３枚ともページ寸法の透過PNGで、コマのマスクを反映し、独立した枠線 `FRAME` と用紙を含めない。`speech_page.png` に編集可能な文字のプレビューは含めない。各コマフォルダの最下層に白地・コマ外透明の `PANEL_MASK` を置き、背景・人物・吹き出し・編集可能な文字を下レイヤーでクリッピングする。元画像の枠線はフォルダ外・上位の独立した `FRAME` レイヤーに置き、クリッピングしない。`panel_XX/panel_mask.png` はマスク形状の確認用。真に枠外へ飛び出す部分だけ、元画像と見比べて `overflow_regions.json` に `{"panel_01":{"3_CHARACTERS":[{"kind":"polygon","points":[[x,y],...]}]}}` のようにページ座標で指定する。`kind` は `polygon`、`rectangle`、`ellipse`。指定領域とコマ外部分の交差だけをルート層へ出し、コマ内部分はフォルダに残す。未指定のコマ外画素は隠す。層別の要素数と省略した層は `build.json` に記録する。
7. `FRAME` は元画像の画素を流用せず、ページ内で一定の太さの黒い矩形線として描き直す。`preview.png` と元画像を見比べ、列挙した各要素が過不足なく分離されたか確認する。文字欠け、輪郭の重複、背景の穴、コマまたぎを修正して再度 `build` する。`build.json` の画素差も参考にする。画像編集による完全な画素一致は保証できない。

## 編集可能な文字

吹き出し層は大まかな矩形・楕円をそのままアルファにせず、消字後の画像から内側と輪郭を検出して周囲の背景画素を透過させる。人物・前景などの透過層も、生成時に薄い半透明の縁を除去する。`4_BACKGROUND` はコマを覆うベース層なので、この縁取り処理の対象外。検出結果を元画像と見比べ、吹き出しの尻尾や細い線が欠けた場合は画像編集で正しい透過PNGに修正する。

吹き出しとナレーション枠をページ座標の `speech_shapes.json` に記録し、文字のある領域だけ `text_box: [left,top,right,bottom]` を付ける。漫符など文字でない領域は `"ocr": false` とする。元ページを参照画像に画像編集機能で**文字だけを消した同寸法のページ**を生成し、`OUTPUT_DIR/speech_clean_page.png` に保存する。吹き出し内側の色・輪郭・尻尾を保ち、文字消去専用の別レイヤーは作らない。`scripts/png2clip.py extract-speech OUTPUT_DIR OUTPUT_DIR/speech_shapes.json --clean-page OUTPUT_DIR/speech_clean_page.png` で透過吹き出し層を作る。Codexが元画像から文字・方向・書体・行座標を判断し、`codex_text.json` に記録する。`build` 時に同梱の書き出しコードでネイティブCLIP STUDIOテキストレイヤーを吹き出し層の上へ配置する。結果は `ocr.json` に記録する。誤読や文字位置は `codex_text.json` を修正する。画像編集の吹き出し画像だけでは文字レイヤーにならないため、必ず `build` とCLIP検証まで実行する。

`--margin` は参照画像に含めるコマ外余白のピクセル数。コマから大きく飛び出す対象がある場合は増やす。編集対象は切り抜いた参照画像と同じ寸法。`manifest.json` は出力内の `source.png` の絶対パスを記録する。

画像編集ツールはPNGの正確な寸法や局所一致を保証しない。`import-layer` は既存ファイルを上書きしない。修正版を取り込む時のみ `--replace` を使う。`--panels` は必須。
