<p align="center">
  <img src="docs/script-dub.svg" width="96" height="96" alt="Script Dub">
</p>

<h1 align="center">Script Dub</h1>

<p align="center"><strong>同一句，聽三種演法。只重錄你想改的那一句。</strong></p>

<p align="center">在 Mac 上完成多角色華語配音、逐句盲聽與繁體字幕。支援 Codex 和命令列。</p>

<p align="center">
  <strong><a href="#start">快速開始</a>　·　<a href="references/demo.json">雙人範例</a>　·　<a href="references/run.md">配音手冊</a>　·　<a href="docs/benchmarks.md">實測結果</a></strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="docs/stack.svg" width="464" alt="macOS Apple Silicon、Qwen3-TTS、Codex、MIT"></a>
</p>

---

**Script Dub** 把劇本和角色設定變成一份能逐句修改的錄音。每個角色先試音，再用同一段乾聲配完整集。每句可產生 2 至 5 個版本，讓你先聽表演，自己選擇，或交給本機辨識器初選。

[![《夜班》實際試聽畫面。切換三個版本，沿用相對播放位置，再匯出選擇。](docs/listening.png)](references/run.md#listen)

<p align="center"><sub>《夜班》實際選聲畫面。拖曳波形找位置，按 1、2、3 切換演法。</sub></p>

## 在同一句上試三種演法

> **安祺**　最後一班船開了嗎？
>
> **小岳**　還沒，我在等你。
>
> **安祺**　那你回頭看。

想讓第三句聽起來像一個驚喜？先盲聽安祺的三種讀法。選定後保留前兩句，用檔案比對確認它們連一個位元組都沒有變。改天要把回答延後半秒，也可以直接重混。

| 想做的事 | 怎麼做 |
| --- | --- |
| 讓劇中人一直用同一個聲音 | 保留[角色表](references/voices.json)與工作區中的試音，續集可以接著用。 |
| 人名照原稿顯示，讀音另外指定 | 用整部作品共用的讀音表，或只替一行填入發音稿。 |
| 換一種情緒，保留前後兩句 | 在離線盲聽頁挑另一個版本，或標記那一句重錄。 |
| 確認改動範圍 | 比對逐句 WAV、混音左右聲道、停頓和字幕時間。 |

<a id="start"></a>

## 快速開始

如果你已安裝 Codex，將這個資料夾當作一個完整 Skill。首次安裝可執行以下指令。若已經有同名技能或自訂角色，保留它們，另行下載並依手冊使用 CLI。

```sh
git clone https://github.com/CYC583/script-dub.git "${CODEX_HOME:-$HOME/.codex}/skills/script-dub"
```

開啟新對話，附上劇本和角色設定，試著這樣說。

> 請用 $script-dub 配第一集。安祺講話很輕，不喜歡讓人知道她很開心。小岳剛下班，先喘一口氣才回答。小岳的聲音從電話傳來。最後一句讓我盲聽三版，保留繁中字幕。

下次可以接著說「把最後一句改用第二版，前面不要動。請驗收補錄範圍」。續集請保留同一個工作區。只有文字設定時，重新合成的聲線可能有差異。

## 命令列安裝與操作

### 先驗稿，不下載模型

在倉庫根目錄執行。只使用 Python 標準函式庫，建議 Python 3.13。`check` 會列出角色、句數、候選總數和需要核對讀音的句子。

```sh
python3 -B scripts/dub.py check references/demo.json
python3 -B -m unittest discover -s tests -p 'test_sheet.py'
```

### 在 Mac 配出三句對白

需要 Apple Silicon、可用的 Metal、uv、FFmpeg、ffprobe 和 curl。模型約 4.1 GB，另需套件與工作空間。首次安裝會連網，推論與辨識使用本機檔案。沒有雲端推論帳號或 API 金鑰的需求。請在同一個終端機依序執行，已有環境就略過建立步驟。

```sh
R="$HOME/.cache/script-dub/v1"
WORK="$HOME/ScriptDub/night"
mkdir -p "$R"
test -e "$R/venv" || uv venv --python 3.13 "$R/venv"
PY="$R/venv/bin/python"
UV_HTTP_TIMEOUT=300 uv pip install --python "$PY" --only-binary :all: -r scripts/requirements.txt
python3 -B scripts/models.py "$R/weights"
"$PY" -B scripts/dub.py run references/demo.json --work "$WORK" --models "$R/weights"
```

最後一行的 `output` 是本次匯出目錄。每次匯出會另存一版。

| 檔案 | 用途 |
| --- | --- |
| `preview.m4a` | 手機聽整段對白，AAC 雙聲道 |
| `mix.wav` | 剪輯用的 48 kHz、24 位元混音 |
| `lines/*.wav` | 用穩定句子 ID 命名的獨立人聲 |
| `captions.srt` | 依實際取樣長度和指定停頓產生的字幕，保留輸入字形 |
| `report.json` | 候選錄音、選擇結果、轉錄、時間碼和待聽辨原因 |

### 用耳朵選版本

把 `BEFORE` 換成上一段的 `output` 路徑。盲聽檔是單一 HTML，本機瀏覽器即可播放。可以從波形拖曳，或用 1 至 5 切換版本、方向鍵換句。切換時沿用相對進度。評選單可下載成 JSON。

```sh
BEFORE="/path/to/work/exports/e01-..."
python3 -B scripts/listen.py takes references/demo.json "$BEFORE" "$WORK/review-01" --ids night_03
```

打開 `review-01/listen.html`。每句的版本順序都會打亂，對照表只保存在 `key.json`。評選後把 `VOTES` 填入下載的檔名。若選了「這句重錄」，下一步用 `run` 代替 `remix`。詳見[盲聽與驗收](references/run.md#listen)。

```sh
VOTES="/path/to/votes.json"
python3 -B scripts/listen.py resolve "$WORK/review-01/key.json" "$VOTES" \
  --job references/demo.json --out "$WORK/selected.json"
"$PY" -B scripts/dub.py remix "$WORK/selected.json" --from "$BEFORE"
```

若確實換了第三句，指定新目錄為 `AFTER` 後執行驗收。若第三句沒變、其他句被改、順序錯誤、時間碼異常或漏句，指令會回傳非零狀態。

```sh
python3 -B scripts/guard.py "$BEFORE" "$AFTER" --only night_03
```

### 讓其他配音系統參加同稿盲測

準備兩份目錄，每句各一個以相同 ID 命名的 WAV。可比較不同模型或同一位角色的兩種表演。只提供 `listen.html` 給聽者，將評選 JSON 帶回本機解碼。請先確認有權分享台詞與聲音。

```sh
python3 -B scripts/listen.py duel references/demo.json "$LEFT" "$RIGHT" "$WORK/duel-01"
python3 -B scripts/listen.py resolve "$WORK/duel-01/key.json" "$VOTES"
```

結果分開計算左方、右方、平手和都不採用。兩邊先轉成 24 kHz 單聲道並做近似音量匹配。此方法適合比較表演、發音和自然度。要比較母帶品質請回到原檔。單次投票只代表這次選擇。

## 如何衡量速度與品質

- `run` 用 [Qwen3-TTS VoiceDesign 和 Base](https://github.com/QwenLM/Qwen3-TTS#voice-design-then-clone) 建立及沿用原創聲線。[MLX Audio](https://github.com/Blaizzy/mlx-audio) 負責推論，[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 執行 SenseVoice 回讀。試音時以語言辨識攔截非華語輸出。拼音、語速、音高和削波協助挑選，仍需人工聽懂人名、聲調、情緒和接話。
- `remix` 可改候選、停頓、速度或電話效果，無須讀取語音模型。音訊處理依來源內容與效果參數重用已校驗的逐句結果。改台詞或重錄請使用 `run`。
- 同一台機器執行下列指令即可分開量測。第一種基準測試用 16 句短測試音，三輪比較冷、熱快取的混音與輸出，逐一驗證 WAV。第二種會用實際模型跑首次生成、改選、調停頓與重錄，包含 Python 程序啟動、混音和檢查，輸出存到新目錄。兩者都不包含模型下載。

```sh
"$PY" -B -m unittest discover -s tests -v
"$PY" -B tests/benchmark.py
"$PY" -B tests/benchmark.py --models "$R/weights" --out "$HOME/ScriptDub/measure-01"
```

## 範圍與隱私

目前以台灣華語劇本、依序接話為主。錄音單保留原字幕，可另外提供整部作品的 `glossary` 讀音表和逐句 `reading`。未提供對嘴、重疊對話、Windows 或 CUDA 推論。盲聽網頁和評選功能可以獨立於模型使用。

原始劇本、乾聲、候選、報表、對照表和聽評頁都可能含私人內容。放在倉庫之外。此專案僅收錄通用工具和虛構的示範人物，沒有內附權重或人物錄音。

本倉庫原創程式與文件採 [MIT](LICENSE)。外部套件、模型及個別素材的使用條件由各自來源提供，請按實際用途查閱。[固定模型版本](scripts/models.json)與[套件清單](scripts/requirements.txt)可供核對。


## 參與開發

先看[實測條件和限制](docs/benchmarks.md)，或閱讀 [Skill 指令](SKILL.md)。有發音問題或能讓剪輯更快的做法，歡迎按[貢獻指南](CONTRIBUTING.md)提供一個可以重現的例子。
