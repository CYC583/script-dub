# 錄音單與執行手冊

## 1　位置與環境

指令由代理執行。將 `S` 設為此技能的 scripts 絕對路徑，`R` 設為本機獨立執行環境，`WORK` 設為這部作品專用的空白目錄或先前建立的同一工作區。把 `JOB` 設為分集錄音單的完整檔名。每次呼叫都帶齊變數。不要把原始台詞拼進 shell 命令。

Mac arm64、Python 3.13、Metal、FFmpeg、ffprobe、curl。初次下載模型約 4.1 GB，套件約 0.6 GB，另預留安裝和音檔空間。沒有相容 GPU 時仍可驗稿。以實際技能路徑為準。

```sh
S="${CODEX_HOME:-$HOME/.codex}/skills/script-dub/scripts"
R="$HOME/.cache/script-dub/v1"
command -v uv
command -v ffmpeg
command -v ffprobe
uname -m
df -h .
```

先做不需模型的檢查。可直接編製 [demo.json](demo.json) 格式的錄音單。若原稿使用「安祺：等我。」或粗體姓名，每句一行，可將角色表存成只含 cast 內部內容的 UTF-8 JSON，再執行轉檔。星號標示的動作與整行括號註記不念，含混格式需核對。以「## 第 01 集　集名」分段的多集稿加上 `--section`。預設拒絕覆寫錄音單。

```sh
python3 -B "$S/sheet.py" "$SOURCE" "$CAST" "$JOB" --episode 1
python3 -B "$S/dub.py" check "$JOB"
```

## 2　錄音單欄位

| 欄位 | 使用方式 |
|---|---|
| episode、title | 正整數集號及選填集名。每集獨立一份。 |
| variants | 每句 2 至 5 版。預設第一集 3 版，其後 2 版。 |
| glossary | 全集共用的讀音表，例如 `{"AI 站":"智慧站","AI":"人工智慧"}`。原詞精確比對，長詞優先，只替換一次。明填 reading 時以該句為準。請檢視人名或縮寫出現在其他字詞中的情況。 |
| cast | 角色名對應聲線設定。可直接寫 direction、sample、整數 seed，或使用 [voices.json](voices.json) 中的 preset 代碼。 |
| direction | 描述音色及具體表演。例「台灣華語，三十歲左右，壓低聲音提醒朋友。說到最後才鬆一口氣，語氣自然，無配樂」。 |
| sample | 合成參考聲音的實際試音台詞，建議 20 至 40 字，最多 65 字。 |
| seed | 可選的 32 位非負整數。未填時按角色和設定產生。 |
| ref_text | 若試音實際念出的字和 sample 有出入，聽辨後可提供準確逐字稿。保留 sample 與 seed，避免重做同一試音。不要為了迎合辨識分數擅改。 |
| lines | 有序清單，每句需要 speaker 與 text。 |
| id | 建議穩定編號，如 night_03。限 1 至 64 個英數、底線和連字號，英數開頭且不分大小寫唯一。改稿不要重編既有 ID。 |
| text、reading | text 保留字幕原字，用半形豎線換行。reading 選填，取代實際朗讀內容。文字轉檔也接受「小岳：9 點。 ~ 九点。」。單句原文過長時按換氣點拆開。 |
| phone | 電話音填 true。文字稿的「小岳（通話）」會套用小岳聲音及電話效果。 |
| gap_ms | 句前停頓 0 至 60000 毫秒。預設首句 100，其餘 160。短促接話可用 0 至 80，猶豫可用 300 至 600。 |
| speed | 0.8 至 1.25 倍。先試 3% 至 6% 的調整。 |
| temperature | 預設 0.647。補錄可試 0.68 至 0.83。 |
| pick | 指定第幾個候選，從 1 起算。0 代表自動。 |
| pick_sha256 | 盲聽選聲時一併記下錄音內容的驗證碼，防止用錯版本。切勿手填。 |
| retake | 整數 0 至 999。只增加需要新版本的句子，同時清除該句舊 pick 和 pick_sha256。 |

## 3　首次準備和合成

確認版本、空間和使用者對素材保留的要求。僅在沒有相容環境時新建 venv。可改用獨立的 Python 3.13 venv 加 pip。禁止覆蓋其他用途的環境。

```sh
mkdir -p "$R"
test -e "$R/venv" || uv venv --python 3.13 "$R/venv"
UV_HTTP_TIMEOUT=300 uv pip install --only-binary :all: --python "$R/venv/bin/python" -r "$S/requirements.txt"
python3 -B "$S/models.py" "$R/weights"
```

下載器按 [固定版本清單](../scripts/models.json) 取得兩組 Qwen3-TTS 4-bit 權重及 SenseVoice。相同檔案盡量用硬連結共用。中斷後重跑安裝程式，可從 .part 嘗試續傳。現有檔案校驗失敗時，改用新的獨立目錄或經確認後隔離損壞檔案。每次合成都會在本機重新核對檔案大小與雜湊。

```sh
"$R/venv/bin/python" -B "$S/dub.py" run "$JOB" --work "$WORK" --models "$R/weights"
```

預設同聲線、同溫度和同重錄編號每 10 句候選一批。記憶體不足先用 `--batch 3`，必要時再降到 1。沙箱看不到 GPU 時依當前權限使用本機 Metal。同一工作區同時只跑一份錄音單。

## 4　審聽與重配

- voices 保存 24 kHz 乾聲及試音說明。VoiceDesign 用溫度 0.79、top_k 45、top_p 0.97。Base 用固定乾聲與逐字稿，top_k 49、top_p 0.955、重複懲罰 1.035。即使種子一樣，不同批次與硬體也可能有差異。續集要保留聲線與工作區。
- takes 保存候選錄音和辨識結果。SenseVoice 回讀後比對拼音、語速、音高與削波。拼音比對可能漏掉聲調和同音歧義。檢查試音、呼喊、人名及前後接話。聽辨後再決定選聲或補錄。
- exports 每次產生獨立版本。命令最後一行的 output 是完整輸出目錄，review 是待審句號，review_voices 是待審聲線。report.json 包含試音文字、候選、時間碼、評分和旗標。用 alternatives 的 file 到 takes 找候選乾聲。
- 只改 pick、停頓、速度或電話效果可重用候選。改發音稿或 retake 只生成受影響句子。改試音則會影響該演員。換集時保留同一作品的 WORK。
- 混音為依序對話，每句獨立調整音量，電話聲混入 62% 窄頻和 38% 原聲。預設輸出 48 kHz、24 位元 WAV，另製作 AAC 預覽和 UTF-8 SRT。實際時長決定字幕時間。沒有重疊對話或畫面對嘴。

模型試音與對白使用轉換後的簡體發音文字，字幕保留原稿字形。新角色首次試音若只有靜音、未辨識為華語或與試音稿落差過大，最多再試兩個種子。報表的 actual_seed 是實際通過的種子，原始 seed 和試音設定一起用來找回已選錄音。已驗證的聲線可直接沿用。極短台詞、外文和混語容易誤判，人工核對標有「語言待聽辨」的段落。

用以下指令比對補錄前後實際逐句 WAV 的位元組。可看到哪些 ID 的音訊改變、新增或消失。時間軸、字幕和混音總檔仍需另外核對。

```sh
python3 -B "$S/dub.py" compare "$BEFORE" "$AFTER"
```

<a id="listen"></a>

## 5　盲聽、改選和補錄

先把 BEFORE 設為原工作區 exports 下面的一個實際匯出目錄。JOB 指向原錄音單。每次試聽請使用全新的目錄。若要比較其他配音系統的成果，LEFT 和 RIGHT 各自指向含有同名逐句 WAV 的目錄。必須使用同稿、同角色、同樣的混音處理，避免電話音或速度差異干擾判斷。

```sh
python3 -B "$S/listen.py" takes "$JOB" "$BEFORE" "$WORK/choices" --ids night_03
python3 -B "$S/listen.py" duel "$JOB" "$LEFT" "$RIGHT" "$WORK/compare"
```

- 兩種模式都會輸出 listen.html 和 key.json。前者含所選台詞與音訊，後者是解碼表。別把解碼表交給聽者。重做試聽會換場次與隨機排列，原評選單不能跨場次套用。
- takes 使用未套電話音的候選乾聲，至少需要兩個有效版本。duel 使用指定 WAV。單句最多一分鐘，頁面內嵌音訊編碼總量上限 24 MiB。長篇可用 --ids 分批。波形可拖曳定位，切換時對齊相對進度。不同版本語速會影響同一字出現的位置。
- 聽者逐句選完後下載評選單。填入 VOTES 的實際位置。下列指令按模式擇一使用。選聲模式另存錄音單，兩組對比只會顯示匿名選項解碼後的計數與逐句結果。

```sh
python3 -B "$S/listen.py" resolve "$WORK/choices/key.json" "$VOTES" --job "$JOB" --out "$WORK/selected.json"
python3 -B "$S/listen.py" resolve "$WORK/compare/key.json" "$VOTES"
```

若只有改選、停頓、速度和電話音，用第一條指令。若選了重錄或改動了發音，改用第二條。不要同時執行。remix 會核對原始報表、候選檔案及雜湊。失去快取時，先核對來源和備份，必要時再以 run 重新合成。

```sh
"$R/venv/bin/python" -B "$S/dub.py" remix "$WORK/selected.json" --from "$BEFORE"
"$R/venv/bin/python" -B "$S/dub.py" run "$WORK/selected.json" --work "$WORK" --models "$R/weights"
```

若預期只有第三句的音訊要變，把 AFTER 設為新匯出目錄。驗收比對前後逐句 WAV 的 SHA-256、台詞順序、其他句的角色、字幕、發音稿及停頓，並按每句取樣數重算字幕位置和總長。它會逐段核對左右聲道與各句錄音是否相符，也會檢查停頓區間是否為靜音。第三句真的變長時，後段整體平移可以通過。任一誤差超過 1 毫秒、預期變動未發生或另有改動，都會結束並回報失敗。這項驗收針對標準 PCM WAV，暫不支援 RF64。它不會判斷表演好壞。

```sh
python3 -B "$S/guard.py" "$BEFORE" "$AFTER" --only night_03
```

若刻意只改停頓，預期逐句 WAV 都相同，用 compare 檢查並另查 SRT 時間。若要比較兩套工具，請交代哪一版是 left、哪一版是 right，列出逐句選擇、平手和都不採用，不應把任一套工具的自評當成人類偏好。
