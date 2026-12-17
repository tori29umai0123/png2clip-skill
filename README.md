# PNG2CLIP Codex Skill

漫画ページをコマごとに透過レイヤーへ分解し、編集可能な CLIP STUDIO PAINT 形式の `page.clip` を作る、UI 不要の Codex スキルです。コマ検出コードと `clipparse` は同梱しており、元の `E:\png2clip` は不要です。モデル重みとフォント本体は配布物に含めません。画像の要素分離と吹き出し内の文字消去には Codex の画像編集機能を使います。CLI だけで画像の意味を自動判定・分離するものではありません。

## スキルとして使う

スキル本体は `png2clip-skill/SKILL.md` にあり、形式検証済みです。ただし、このフォルダのままでは Codex のスキル一覧に自動登録されません。PowerShell で次のようにスキルフォルダ全体をユーザー用のスキル置き場へリンクし、Codex を開き直してください。

```powershell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
$skillPath = (Resolve-Path .\png2clip-skill).Path
New-Item -ItemType Junction -Path "$HOME\.agents\skills\png2clip" -Target $skillPath
```

このコマンドはリポジトリのルートで実行します。同名フォルダが既にある場合は内容を確認してから更新してください。開き直したら `/skills` で `png2clip` を確認し、画像とともに `$png2clip` を指定して依頼できます。依存パッケージは `png2clip-skill/requirements.txt` を参照してください。自動コマ検出は現状 CUDA 対応 GPU が必要です。GPU がなければ Codex が画像を見てコマ座標を記録し、`--panels` で渡してください。OCR と書体判定は CPU 実行も可能ですが、Codex による自動代替はまだ実装していません。

## モデルとフォント

モデル重みとフォント本体は `.gitignore` で除外しています。ローカルモデルを使う場合は `python -m pip install -r png2clip-skill/requirements.txt` の後、リポジトリのルートで次を実行してください。初回は約1.1GBのダウンロードが必要です。

```powershell
python png2clip-skill\scripts\download_models.py
```

取得元は [Koharu Layout HighRes](https://huggingface.co/mayocream/koharu-layout-highres)、[RT-DETRv4-X Manga109-s v2](https://huggingface.co/aoiandroid/rtdetrv4-x-manga109s_v2)、[Hayai OCR v2.7 Supernova](https://huggingface.co/JustANormalTinkerer/hayai-ocr-v2.7-supernova)、[YuzuMarker FontDetection](https://huggingface.co/mayocream/yuzumarker-fontdetection) です。必要なモデルだけ `download_models.py koharu rtdetr` のように選択することもできます。ダウンロード先は `png2clip-skill/vendor/png2clip/models/` です。

書体ごとのフォントは `png2clip-skill/vendor/png2clip/fonts.ini` の `[fonts]` にある `mincho`、`gothic`、`rounded`、`pop`、`other` で指定します。アンチック体の判定も `mincho` に統合し、既定では `GenEiAntiqueNv5-M.ttf` を使います。値にはインストール済みフォントのファイル名、`vendor/png2clip/fonts/` 内のファイル名、または絶対パスを使えます。例えば `gothic = GenEiMGothic2-Black.ttf` や `mincho = C:\Windows\Fonts\MyMincho.ttf` と指定できます。既定の名前に対応するフォントを用意するか、INIを手元のフォント名へ変更してください。[源暎フォントの公式配布ページ](https://okoneya.jp/font/download)と[M PLUS Rounded 1c の配布ページ](https://fonts.google.com/specimen/M+PLUS+Rounded+1c)を参照し、各自で入手・導入してください。

作業前に `python png2clip-skill\scripts\png2clip.py check-fonts` を実行すると、5書体の検出結果と使用するファイルを確認できます。不足があれば終了コード1で停止するため、フォントをインストールするか、ユーザーが選んだ既存フォントを `fonts.ini` に指定して再実行してください。スキルはフォントを自動取得・代替しません。

`outputs/` と Python キャッシュもGit管理から除外します。公開前には、同梱コード・CLIPテンプレートなどの再配布条件を確認してください。

## 原稿サイズ

`prepare` の `--mode` で選びます。省略時は `original` で、入力画像のピクセル寸法を変えずに出力します。

| モード | 動作 |
| --- | --- |
| `original` | 入力の原寸・350 dpi。既定値。 |
| `web` | 余白を追加せず、縦横比を保って最大1080×1920 pxに収める。小さい画像は拡大しない。72 dpi。 |
| `manuscript` | 仕上がり寸法＋塗り足しのキャンバスを作り、絵を仕上がり領域内に中央配置する。 |

印刷用の `--preset` は `A4/A5/A6/B4/B5/B6` の各 `-mono`（600 dpi）・`-color`（350 dpi）、`commercial-3mm` と `commercial-5mm`（仕上がり220×310 mm・600 dpi）から選べます。印刷モードの既定は `B5-mono`、通常の用紙プリセットの塗り足しは各辺5 mmです。原画像の外側に存在しない絵は生成されず、余白は白になります。最終的な入稿仕様は印刷所の指定を確認してください。

```powershell
python png2clip-skill\scripts\png2clip.py prepare input.png output-original
python png2clip-skill\scripts\png2clip.py prepare input.png output-web --mode web --web-max-width 1080 --web-max-height 1920
python png2clip-skill\scripts\png2clip.py prepare input.png output-print --mode manuscript --preset B5-mono
```

非原寸モードでは `source_original.png` に入力を保存し、`source.png` とコマ座標・参照画像・OCR・CLIP の寸法を出力キャンバスへ変換します。`--panels` のコマ座標と `--margin` は**入力画像上**で指定します。モードの変更は `prepare` 時に行い、その後のレイヤー生成・`build` は同じ出力ディレクトリで進めてください。既に作成した `page.clip` はモード指定だけで後から変わりません。

## 作業の流れ

1. `prepare INPUT OUTPUT_DIR` でコマを検出します。自動検出が難しい場合は `--panels panels.json` で入力画像上のコマ位置を指定します。
2. Codex がページと各 `panel_XX/reference.png` を確認し、各コマの実在する要素だけを `inventory.json` に記録します。4種類すべてを機械的に作りません。
3. Codex の画像編集で必要な透過 PNG を生成します。`1_SPEECH_BALLOONS` は吹き出し・漫符、`2_FOREGROUND` は独立した前景、`3_CHARACTERS` は主体人物と所持品・乗り物、`4_BACKGROUND` は背景・モブ・効果線です。生成した PNG は `import-layer` で取り込みます。吹き出しは輪郭に沿って周囲を透過し、人物・前景などは薄い半透明の縁を除去します。背景ベース層はコマを覆うため、この処理の対象外です。
4. 文字はローカル OCR と書体判定で CLIP の編集可能なテキストレイヤーにします。吹き出し画像では文字を内側の色で消し、別の下地レイヤーは作りません。必要な `speech_shapes.json` や補正方法は `png2clip-skill/SKILL.md` を参照してください。
5. `python png2clip-skill\scripts\png2clip.py build OUTPUT_DIR` で `page.clip`、`preview.png`、`build.json` を出力します。各コマには `PANEL_MASK` を置き、内容を下レイヤーでクリッピングします。枠線は元画像の画素をコピーせず、ページ内で同じ太さの黒線として描き直した独立の `FRAME` レイヤーです。フォルダ外に置き、クリッピングしません。

レイヤーと OCR の詳細手順は `png2clip-skill/SKILL.md` にあります。画像編集による原画像との完全な画素一致は保証されないため、完成後に `preview.png` と元画像を照合してください。
