# PNG2CLIP Codex Skill

漫画ページをコマごとに透過レイヤーへ分解し、編集可能な CLIP STUDIO PAINT 形式の `page.clip` を作る、UI 不要の Codex スキルです。`main` はCodexがコマ・文字・書体を判断する版で、ローカル推論モデルは不要です。CLIP書き出しに必要なコードと空の雛形を同梱しているため、別途 `clipparse` を導入する必要はありません。元の `E:\png2clip` も不要です。画像の要素分離と吹き出し内の文字消去には Codex の画像編集機能を使います。CLI だけで画像の意味を自動判定・分離するものではありません。

## 出力例

次の例は、4コマの漫画画像から作った **B5仕上がり・600 dpi** のCLIPです。コマは基本枠内に収め、文字は編集可能なテキストレイヤー、枠線は独立した `FRAME` レイヤーにしています。

元画像からテキスト・吹き出し・人物・背景をコマごとに分離した例です。テキスト列はクリスタ仕様の編集可能な文字レイヤーを描画したもので、吹き出しや手描き文字は含みません。人物の階調を元絵に合わせ、右列には最新の背景レイヤー画像を表示しています。

![漫画画像をテキスト・吹き出し・人物・背景のレイヤーに分離した例](docs/images/layer-separation.png)

最新版の `page.clip` と同じビルドから出力したプレビューです。背景は原稿の線画とグレーの塗りを保って隠れた部分を補完し、人物は元絵の階調に合わせています。吹き出し・編集可能な文字を重ね、コマ枠は独立した `FRAME` にしています。

![最新版のB5原稿プレビュー。4コマ、人物、吹き出し、編集可能な文字を合成](docs/images/b5-preview.png)

人物だけを表示した透過PNGです。背景や吹き出しを除き、元絵の白地・グレー・黒の階調を保っています。

![元絵の階調に合わせた人物レイヤーだけを表示](docs/images/b5-characters.png)

背景だけを表示すると、人物や吹き出しで隠れる箇所も描かれています。原稿の構図とシンプルな線画を基準に補完していますが、生成した背景の細部は元画像と完全には一致しません。黒い部分は透過領域を見やすく表示したものです。

![最新版の背景レイヤーだけを表示。各コマの隠れた箇所を補完](docs/images/b5-background.png)

コマごとに実在する要素だけを分けます。次は文字を消した吹き出しだけを重ねた透過PNGです。人物・背景・コマ枠線や編集可能な文字は含みません。

![吹き出しレイヤーだけを表示した透過PNG](docs/images/b5-speech.png)

| 要素 | 出力内容 |
| --- | --- |
| 吹き出し・文字 | 吹き出しは透過画像、活字は編集可能なCLIPテキスト |
| 手描き文字・漫符 | 必要なコマだけ、別々の画像レイヤー |
| 前景・人物・背景 | 各コマで必要な種類だけ透過画像レイヤー |
| コマ枠・用紙 | 独立した `FRAME` と用紙レイヤー |

同じ種類の要素だけを重ねた確認用PNGも出力します。画像レイヤーは出力キャンバスの寸法に合わせて配置するため、**600 dpiの設定だけで元画像にない細部が増えるわけではありません**。印刷品質を重視する場合は高解像度の元画像から分離し、入稿前に印刷所の仕様を確認してください。

## スキルとして使う

スキル本体は `png2clip-skill/SKILL.md` にあり、形式検証済みです。ただし、このフォルダのままでは Codex のスキル一覧に自動登録されません。PowerShell で次のようにスキルフォルダ全体をユーザー用のスキル置き場へリンクし、Codex を開き直してください。

```powershell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
$skillPath = (Resolve-Path .\png2clip-skill).Path
New-Item -ItemType Junction -Path "$HOME\.agents\skills\png2clip" -Target $skillPath
```

このコマンドはリポジトリのルートで実行します。同名フォルダが既にある場合は内容を確認してから更新してください。開き直したら `/skills` で `png2clip` を確認し、画像とともに `$png2clip` を指定して依頼できます。依存パッケージは `png2clip-skill/requirements.txt` を参照してください。Codex が画像を見てコマ座標・文字・書体を判断します。

## フォントと依存関係

Python依存は以下で導入します。推論モデルの重みは不要です。フォント本体は配布物に含みません。

```powershell
python -m pip install -r png2clip-skill/requirements.txt
```

CLIP書き出しに必要な実装は同梱済みです。リポジトリのルートから次を実行してファイルを確認してください。

```powershell
python png2clip-skill/scripts/png2clip.py check-deps
```

書き出し方式に必要な空のCLIP雛形を `png2clip-skill/assets/emptyimage.clip` に同梱しています。これは[clipparseの配布物](https://github.com/wamsoft/clipparse/blob/master/samples/emptyimage.clip)に由来します。レイヤー書き出しの実装は同プロジェクトの必要な部分を取り込んだものです。出典とMITライセンス表記は `THIRD_PARTY_NOTICES.md` を参照してください。

ローカル推論版は退避ブランチ `fallback/local-model` に保存しています。必要な場合は作業ツリーを整理してから `git switch fallback/local-model` に切り替え、そのブランチの README を参照してください。`main` にはローカルモデル用コード・依存・ダウンローダーを含めません。`git switch main` でCodex版に戻れます。

書体ごとのフォントは `png2clip-skill/vendor/png2clip/fonts.ini` の `[fonts]` にある `mincho`、`gothic`、`rounded`、`pop`、`other` で指定します。アンチック体の判定も `mincho` に統合し、既定では `GenEiAntiqueNv5-M.ttf` を使います。値にはインストール済みフォントのファイル名、`vendor/png2clip/fonts/` 内のファイル名、または絶対パスを使えます。例えば `gothic = GenEiMGothic2-Black.ttf` や `mincho = C:\Windows\Fonts\MyMincho.ttf` と指定できます。既定の名前に対応するフォントを用意するか、INIを手元のフォント名へ変更してください。[源暎フォントの公式配布ページ](https://okoneya.jp/font/download)と[M PLUS Rounded 1c の配布ページ](https://fonts.google.com/specimen/M+PLUS+Rounded+1c)を参照し、各自で入手・導入してください。

| `fonts.ini` の項目 | 既定の書体 | 配布元 |
| --- | --- | --- |
| `mincho` | 源暎アンチック | [公式ダウンロード](https://okoneya.jp/font/GenEiAntique_v6.0a.zip) |
| `gothic` | 源暎エムゴ Black | [公式ダウンロード](https://okoneya.jp/font/GenEiMGothic_v2.0.zip) |
| `rounded` | M PLUS Rounded 1c Regular | [Google Fonts](https://fonts.google.com/specimen/M+PLUS+Rounded+1c) |
| `pop` | 源暎ぽっぷる | [公式ダウンロード](https://okoneya.jp/font/GenEiPOPle_v1.0.zip) |
| `other` | 源暎エムゴ Regular | [公式ダウンロード](https://okoneya.jp/font/GenEiMGothic_v2.0.zip) |

作業前に `python png2clip-skill\scripts\png2clip.py check-fonts` を実行すると、5書体の検出結果と使用するファイルを確認できます。不足があれば終了コード1で停止するため、フォントをインストールするか、ユーザーが選んだ既存フォントを `fonts.ini` に指定して再実行してください。スキルはフォントを自動取得・代替しません。

`outputs/` と Python キャッシュもGit管理から除外します。本スキルのコードはルートの `LICENSE` に記載したMITライセンスです。フォント・モデルは配布しません。

## ライセンスと謝辞

本スキルはMITライセンスです。**Special Thanks:** [wamsoft/clipparse](https://github.com/wamsoft/clipparse) — CLIP形式の解析と書き出しの参照実装を公開してくださったことに感謝します。必要な部分を取り込み、単体で動作するようにしました。取り込んだコードと空のCLIP雛形の出典・ライセンス表記は `THIRD_PARTY_NOTICES.md` に記載しています。

## 原稿サイズ

`prepare` の `--mode` で選びます。省略時は `original` で、入力画像のピクセル寸法を変えずに出力します。

| モード | 動作 |
| --- | --- |
| `original` | 入力の原寸・350 dpi。既定値。 |
| `web` | 全コマと指定したはみ出し要素の外接範囲で切り抜き、縮小後に四辺約5 pxだけ残す。最大1080×1920 px、拡大なし、72 dpi。 |
| `manuscript` | 全コマの外接矩形を縦横比を保って基本枠内に収める。仕上がり線・裁ち落とし線・トンボを設けた原稿用紙を使う。 |

印刷用の `--preset` は `A4/A5/A6/B4/B5/B6` の各 `-mono`（600 dpi）・`-color`（350 dpi）、`commercial-3mm` と `commercial-5mm`（仕上がり220×310 mm・600 dpi）から選べます。印刷モードの既定は `B5-mono`、通常の用紙プリセットの塗り足しは各辺5 mmです。原画像の外側に存在しない絵は生成されません。最終的な入稿仕様は印刷所の指定を確認してください。

原稿モードの `--preset` は**仕上がり寸法**を表します。用紙・仕上がり・基本枠はプリセットごとに独立して定義しています。既定の `B5-mono` は見本のCLIPに合わせ、A4原稿用紙（210×297 mm）、B5仕上がり（182×257 mm）、基本枠（149×219 mm）、塗り足し5 mm、600 dpiです。

| プリセットのサイズ部分 | 原稿用紙 mm | 仕上がり mm | 基本枠 mm |
| --- | --- | --- | --- |
| `A4` | 257×364 | 210×297 | 172×253 |
| `A5` | 182×257 | 148×210 | 121×179 |
| `A6` | 128×182 | 105×148 | 86×126 |
| `B4` | 297×420 | 257×364 | 210×310 |
| `B5` | 210×297 | 182×257 | 149×219 |
| `B6` | 148×210 | 128×182 | 105×155 |
| `commercial` | 257×364 | 220×310 | 180×270 |

用紙は `--paper-size-mm WIDTH HEIGHT`、仕上がりは `--trim-size-mm WIDTH HEIGHT`、基本枠は `--inner-size-mm WIDTH HEIGHT`、塗り足しは `--bleed-mm MM` でそれぞれ独立して変更できます。既定の塗り足しは通常5 mm、`commercial-3mm` は3 mmです。基本枠値はこのスキルの初期値で、印刷所共通の規格とは限りません。全コマはコマ間の比率を保ったまま基本枠内に収まり、コマ枠線は各 `FRAME` レイヤー、コマ間は用紙の余白として残ります。断裁ずれに備える塗り足しは元画像にある描画だけを配置し、足りない絵を自動生成しません。

裁ち落とし線・仕上がり線・基本枠・トンボは `page.clip` の**CLIP STUDIO PAINTの原稿設定**として記録します。ラスターレイヤーではなく、クリスタの `[表示]→[トンボ・基本枠]` で表示を切り替えるタイプです。`guides.png` は配置確認用の別画像で、`preview.png` にはガイドを描きません。元画像から推測した設定ではないため、入稿前には印刷所の指定寸法と照合してください。

`web` は全コマと `--content-bounds` の和集合を切り抜き基準にします。`manuscript` では全コマが基本枠内に入る倍率で配置し、`--content-bounds LEFT TOP RIGHT BOTTOM` はコマ外にはみ出す絵を保持する範囲として使います。いずれも入力画像の座標で指定し、省略時はコマだけが基準です。`--margin` は各コマの編集用参照画像の余白であり、用紙範囲を広げません。

用紙色は既定の `--paper-color auto` で判定します。コマ外が主に透明なら白い用紙とし、それ以外は元コードと同じくコマ外から白・黒・グレースケールのグラデーションを判定します。誤判定した場合は `--paper-color white`、`black`、または `#RRGGBB` で手動指定できます。最下層の「用紙」とプレビューへ反映します。`original` では用紙色を判定しても入力画像の寸法と画素配置は変えません。

```powershell
python png2clip-skill\scripts\png2clip.py prepare input.png output-original --panels panels.json
python png2clip-skill\scripts\png2clip.py prepare input.png output-web --panels panels.json --mode web --web-max-width 1080 --web-max-height 1920
python png2clip-skill\scripts\png2clip.py prepare input.png output-print --panels panels.json --mode manuscript --preset B5-mono
python png2clip-skill\scripts\png2clip.py prepare input.png output-custom --panels panels.json --mode manuscript --preset B5-mono --paper-size-mm 230 320 --trim-size-mm 190 270 --inner-size-mm 155 230 --bleed-mm 3
python png2clip-skill\scripts\png2clip.py prepare input.png output-web --panels panels.json --mode web --content-bounds 80 120 1200 1800 --paper-color black
```

非原寸モードでは `source_original.png` に入力を保存し、`source.png` とコマ座標・参照画像・OCR・CLIP の寸法を出力キャンバスへ変換します。`--panels` のコマ座標と `--margin` は**入力画像上**で指定します。モードの変更は `prepare` 時に行い、その後のレイヤー生成・`build` は同じ出力ディレクトリで進めてください。既に作成した `page.clip` はモード指定だけで後から変わりません。

## 作業の流れ

Codexがコマ座標を記録した `panels.json` を `prepare --panels panels.json` に渡し、吹き出しごとの読み・書字方向・書体・行座標を `codex_text.json` に記録して `build OUTPUT_DIR` を実行します。詳細は `png2clip-skill/references/codex-mode.md` を参照してください。フォント、Python依存、CLIPテンプレートは必要です。曖昧な文字は自動で創作せず確認します。

1. Codexが元画像からコマを読み順に記録し、`prepare INPUT OUTPUT_DIR --panels panels.json` で入力画像上のコマ位置を指定します。
2. Codex がページと各 `panel_XX/reference.png` を確認し、各コマの実在する要素だけを `inventory.json` に記録します。4種類すべてを機械的に作りません。
3. Codex の画像編集で必要な透過 PNG を生成します。手描き文字・オノマトペは画像のまま `1_HANDWRITING`、人物の感情・動作を示す独立したハート・汗などの漫画符号は `1_SYMBOL`、文字を消した吹き出しは `1_SPEECH_BALLOONS`、独立した前景は `2_FOREGROUND`、主体人物と所持品・乗り物は `3_CHARACTERS`、背景・モブ・効果線は `4_BACKGROUND` に分けます。記号的な表現でも、背景面の装飾・図解や集中線・スピード線など画面を構成する効果は `4_BACKGROUND` に含めます。規則的な活字だけを編集可能なCLIPテキストにします。生成した PNG は `import-layer` で取り込みます。吹き出しは輪郭に沿って周囲を透過し、人物・前景などは薄い半透明の縁を除去します。背景ベース層はコマ枠線を含めず、コマの外側へ少しアウトペイントしてから配置します。はみ出した背景は `PANEL_MASK` で隠し、枠線は独立した `FRAME` で描きます。背景ベースはコマを覆うため、透過層の縁取り処理の対象外です。
4. Codexが文字と書体を判定し、`codex_text.json` からCLIPの編集可能なテキストレイヤーにします。吹き出し画像では文字を内側の色で消し、別の下地レイヤーは作りません。必要な `speech_shapes.json` や補正方法は `png2clip-skill/SKILL.md` を参照してください。
5. `python png2clip-skill\scripts\png2clip.py build OUTPUT_DIR` で `page.clip`、`preview.png`、`build.json` に加え、存在する層だけ `handwriting_page.png`、`symbol_page.png`、`speech_page.png`、`characters_page.png`、`background_page.png` を出力します。各PNGは該当層だけを重ねたページ寸法の透過画像で、コマのマスクを反映し、独立したコマ枠線 `FRAME` や用紙は含みません。`speech_page.png` には編集可能なテキストのプレビューも含めません。要素がない層はPNGを作らず、再ビルド時に残っていた古いPNGも除去します。実際に出力したファイルは `build.json` の `layer_previews` に記録します。各コマには `PANEL_MASK` を置き、内容を下レイヤーでクリッピングします。枠線は元画像の画素をコピーせず、ページ内で同じ太さの黒線として描き直した独立の `FRAME` レイヤーです。フォルダ外に置き、クリッピングしません。

レイヤーと OCR の詳細手順は `png2clip-skill/SKILL.md` にあります。画像編集による原画像との完全な画素一致は保証されないため、完成後に `preview.png` と元画像を照合してください。
