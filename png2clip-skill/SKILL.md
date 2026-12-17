---
name: png2clip
description: 漫画ページ画像をコマごとに4種類の透過レイヤーへ分解し、UIを使わずCLIPとPNGにする。PNG2CLIPのコマ検出とCodexの画像編集を組み合わせるときに使う。
---

# PNG2CLIP レイヤー分解

## 原稿サイズ
`prepare` の `--mode` で出力キャンバスを選ぶ。省略時の `original` は入力と同じピクセル寸法（350 dpi）。`web` は余白を追加せず、縦横比を維持して `--web-max-width`（既定1080 px）と `--web-max-height`（既定1920 px）に収める。小さい画像は拡大せず、72 dpi にする。`manuscript` は元スクリプトの印刷用プリセットを使い、仕上がり寸法に塗り足しを加えたキャンバスへ、絵を仕上がり領域内に縦横比を保って中央配置する。`--preset B5-mono` が既定で、A4/A5/A6/B4/B5/B6 の `-mono`（600 dpi）と `-color`（350 dpi）、`commercial-3mm` / `commercial-5mm`（220×310 mm・600 dpi）も選べる。例: `scripts/png2clip.py prepare INPUT.png OUTPUT_DIR --mode manuscript --preset B5-mono`。元画像は非原寸モードで `source_original.png` に保存され、コマ座標・参照画像・OCR・CLIPの寸法とDPIは変換後のキャンバスに合わせる。`--panels` と `--margin` は入力画像上の座標・ピクセル数で指定する。

検出コード・ローカルOCR連携・書体判定コード・`clipparse`・CLIPテンプレートは `vendor/png2clip/` に同梱済み。モデル重みとフォント本体は含まない。ローカルモデルを使う場合は `scripts/download_models.py` で取得し、フォントは `vendor/png2clip/fonts.ini` で設定する。導入方法はリポジトリの `README.md` を参照する。`E:\png2clip` の存在は不要。Web UI は起動しない。Python の依存パッケージは `requirements.txt` を参照する。元画像は `OUTPUT_DIR/source.png` に複製される。

## 手順

最初に `scripts/png2clip.py check-fonts` を実行し、`fonts.ini` で指定した5書体が利用可能か確認する。不足があれば勝手に代替・ダウンロードせず、ユーザーにインストールを勧めるか、使用したい既存フォントを指定してもらう。`vendor/png2clip/fonts.ini` の該当項目をファイル名または絶対パスに変更して再確認する。Windows ではユーザー別インストール先とシステムのフォントフォルダも検索する。アンチック体は `mincho` として扱う。

1. `scripts/png2clip.py prepare INPUT.png OUTPUT_DIR` でコマの順序、座標、参照画像を作る。自動検出が使えない場合やコマを修正したい場合は `--panels panels.json` を渡す。JSON はページ座標の `[{"x":0,"y":0,"width":100,"height":100,"polygons":[[[0,0],[100,0],[100,100],[0,100]]]}]`。`polygons` は省略できる。
2. エージェントがページ全体と各 `panel_XX/reference.png` を `view_image` で見て、**コマごとに要素を1個ずつ数える**。`inventory.json` の各コマの `elements` に要素名を列挙し、確認後に `reviewed` を `true` にする。`reference.png` の余白に写った隣のコマの要素は数えない。境界や重なりが曖昧なら元ページとコマ多角形を照合する。推測で全4層を埋めない。
3. 要素が1個以上あるカテゴリだけ、Codex の組み込み画像編集 `image_gen` を使い、同じ構図・縦横比の透過PNGを **レイヤーごとに1回ずつ** 作る。プロンプトにはその層の列挙した要素と個数を入れ、他のカテゴリの要素を含めない。画像編集結果は `scripts/png2clip.py import-layer OUTPUT_DIR PANEL_NUMBER LAYER_NAME GENERATED.png` で取り込む。寸法が違い、縦横比の差が2%以内なら `--resize` で合わせてから画像を確認する。位置がずれていれば再編集する。
   吹き出しは後述の「編集可能な文字」手順を優先し、文字入り画像をそのまま取り込まない。吹き出し形状の数は `inventory.json` の吹き出し層の要素数と合わせる。
4. `1_SPEECH_BALLOONS.png` = 文字を消した吹き出し・漫符、CLIPの同層直上 = 編集可能な文字、`2_FOREGROUND.png` = 独立した前景物体、`3_CHARACTERS.png` = 主体人物・所持品・騎乗動物・乗り物、`4_BACKGROUND.png` = 背景・モブ・集中線・スピード線。所持品・騎乗物は関連する主体と同じ層に置き、数えるときは別要素として記録する。背景の場面は1要素、独立したモブや効果線のまとまりは別要素として記録する。要素のない層はファイルを作らない。透明な余白を保ち、前景と人物の境界、細い線を参照と照合する。
5. 背景層は人物や吹き出しに隠れた部分を自然につなげる。編集時は元のコマ画像を参照し、構図、線画、文字を維持するよう指定する。各層のアルファは実際の透明度を持つこと。被写体がコマ枠を越える場合、`reference.png` に含まれる余白まで被写体を残す。
6. `scripts/png2clip.py build OUTPUT_DIR` を実行する。`inventory.json` の件数とPNGの有無、寸法・RGBA・配置を検査し、`page.clip`、`preview.png`、`build.json` を書く。各コマフォルダの最下層に白地・コマ外透明の `PANEL_MASK` を置き、背景・人物・吹き出し・編集可能な文字を下レイヤーでクリッピングする。元画像の枠線はフォルダ外・上位の独立した `FRAME` レイヤーに置き、クリッピングしない。`panel_XX/panel_mask.png` はマスク形状の確認用。真に枠外へ飛び出す部分だけ、元画像と見比べて `overflow_regions.json` に `{"panel_01":{"3_CHARACTERS":[{"kind":"polygon","points":[[x,y],...]}]}}` のようにページ座標で指定する。`kind` は `polygon`、`rectangle`、`ellipse`。指定領域とコマ外部分の交差だけをルート層へ出し、コマ内部分はフォルダに残す。未指定のコマ外画素は隠す。層別の要素数と省略した層は `build.json` に記録する。
7. `FRAME` は元画像の画素を流用せず、ページ内で一定の太さの黒い矩形線として描き直す。`preview.png` と元画像を見比べ、列挙した各要素が過不足なく分離されたか確認する。文字欠け、輪郭の重複、背景の穴、コマまたぎを修正して再度 `build` する。`build.json` の画素差も参考にする。画像編集による完全な画素一致は保証できない。

## 編集可能な文字

吹き出し層は大まかな矩形・楕円をそのままアルファにせず、消字後の画像から内側と輪郭を検出して周囲の背景画素を透過させる。人物・前景などの透過層も、生成時に薄い半透明の縁を除去する。`4_BACKGROUND` はコマを覆うベース層なので、この縁取り処理の対象外。検出結果を元画像と見比べ、吹き出しの尻尾や細い線が欠けた場合は画像編集で正しい透過PNGに修正する。

吹き出しとナレーション枠をページ座標の `speech_shapes.json` に記録し、文字のある領域だけ `text_box: [left,top,right,bottom]` を付ける。漫符など文字でない領域は `"ocr": false` とする。元ページを参照画像に画像編集機能で**文字だけを消した同寸法のページ**を生成し、`OUTPUT_DIR/speech_clean_page.png` に保存する。吹き出し内側の色・輪郭・尻尾を保ち、文字消去専用の別レイヤーは作らない。`scripts/png2clip.py extract-speech OUTPUT_DIR OUTPUT_DIR/speech_shapes.json --clean-page OUTPUT_DIR/speech_clean_page.png` で透過吹き出し層を作る。元画像を使ってローカルHayai OCRと書体判定を実行し、`build` 時に `clipparse` のネイティブCLIP STUDIOテキストレイヤーを吹き出し層の上へ配置する。結果は `ocr.json` に記録する。誤読や文字位置は `text_corrections.json` で補正する。値はOCRの行数に対応する文字列配列、または `{"lines":[{"text":"...","bounds":[left,top,right,bottom]}]}` のページ座標で指定する。画像編集の吹き出し画像だけでは文字レイヤーにならないため、必ず `build` とCLIP検証まで実行する。

`--margin` は参照画像に含めるコマ外余白のピクセル数。コマから大きく飛び出す対象がある場合は増やす。編集対象は切り抜いた参照画像と同じ寸法。`manifest.json` は出力内の `source.png` の絶対パスを記録する。

画像編集ツールはPNGの正確な寸法や局所一致を保証しない。`import-layer` は既存ファイルを上書きしない。修正版を取り込む時のみ `--replace` を使う。GPUや推論パッケージがない場合は `--panels` でコマ位置を指定できる。
