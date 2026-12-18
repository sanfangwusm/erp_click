# Oracle EBS Java Forms 自動化 MVP

這個 Windows 桌面工具以 PyAutoGUI 操作 Oracle EBS Java Forms，不使用 Selenium，也不依賴 DOM。
提供第一階段 Refresh Data 流程，以及獨立的 ERP 操作錄製、審核與重播介面。

> **操作提醒：**第一次執行請維持 Dry Run。確認視窗、Refresh 範本與辨識位置正確後，才取消勾選 Dry Run。工具不會要求或記錄 ERP 密碼。

## 環境需求

- Windows 10 或 Windows 11
- Python 3.11 以上
- Oracle EBS Java Forms 已登入並開啟
- Refresh Data 按鈕的範本圖片 `assets/refresh.png`

## 安裝

在 PowerShell 進入專案資料夾：

```powershell
cd C:\Users\<使用者名稱>\...\erp_click
py -3.11 -m venv .venv311
.\.venv311\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

若 PowerShell 不允許啟用虛擬環境，可直接使用虛擬環境內的 Python：

```powershell
.\.venv311\Scripts\python.exe -m pip install -r requirements.txt
```

`opencv-python` 供 PyAutoGUI 的 `confidence` 圖片比對使用；若安裝失敗，請確認使用 64 位元 Python 3.11+，再檢查網路或公司套件來源設定。

## 準備 Refresh 範本

1. 在 Oracle EBS 開啟要測試的 Java Forms 畫面，確認 Refresh Data 按鈕可見。
2. 專案已由提供的畫面擷取 `assets\refresh.png`。若畫面大小或樣式不同，請使用 Windows 截圖工具重新擷取 Refresh Data 按鈕本身，覆蓋此檔案。
3. 範本應使用與 ERP 畫面相同的 Windows 顯示縮放、Java Forms 尺寸及色彩外觀。縮放或按鈕樣式變更時，請重新擷取範本。
4. 設定檔 `config.json` 已指定 `assets/refresh.png`。可在介面中選擇其他 JSON 設定檔，但 MVP 只接受一個 `refresh.png` 點擊步驟，以及等待和截圖步驟。

未提供範本或比對逾時時，工具會記錄錯誤並停止，不會猜測座標或盲目點擊。

## 執行

更新程式後，請先重新執行 `python -m pip install -r requirements.txt`，安裝錄製功能使用的 `pynput`。

```powershell
python main.py
```

或：

```powershell
.\.venv311\Scripts\python.exe main.py
```

## 第一階段測試方法

可先執行流程安全測試（不會操作實際桌面）：

```powershell
python -m unittest discover -s tests -v
```

1. 登入 Oracle EBS，開啟含有 Refresh Data 按鈕的表單。
2. 啟動程式，按「偵測 ERP 視窗」，確認顯示的標題、位置及大小正確。
3. 保持 Dry Run 勾選，按「開始執行」。工具會尋找範本但不點擊，等待 3 秒並擷取 ERP 視窗；介面與 `logs\erp_automation.log` 會顯示結果。
4. 開啟 `screenshots` 內的截圖，並確認 Refresh 範本比對位置無誤。
5. 確認無誤後，取消勾選 Dry Run，再執行一次。工具只點選辨識到的 Refresh 圖片中心，不會輸入或修改 ERP 資料。
6. 測試緊急停止可按「緊急停止」；也可將滑鼠移到螢幕左上角觸發 PyAutoGUI FAILSAFE。

## 錄製與重播

1. 在 Oracle EBS **測試環境**登入並開啟要操作的表單，將 ERP 放在主螢幕上。按主介面的「操作錄製與重播」。
2. 按「開始錄製」並確認限制；工具會切換到 ERP。手動操作完成後，回到錄製視窗按「停止錄製」。
3. 清單顯示每個滑鼠點擊的 ERP 相對座標、導覽鍵及與上一個已錄製操作的間隔。選取步驟，按「設定步驟畫面標記」，選擇一張**不含密碼、個資或業務資料**的本機 PNG。每一步都必須設定標記。
4. 標記圖應擷取該步執行前畫面上能區分表單的固定元素；對點擊步驟，圖片**必須包含錄製時的點擊位置**，例如擷取要點擊的按鈕。可裁掉按鈕的焦點虛線邊框，避免焦點變化影響辨識。標記檔不要移動或修改。
5. 按「儲存 JSON」。下次可按「載入 JSON」讀取；若要更換標記圖，請重新選取並再次儲存。
6. 保持 Dry Run 勾選，選擇步驟並按「單步執行選取步驟」驗證。Dry Run 不執行點擊或按鍵，因此畫面不會隨步驟前進；跨畫面的流程可能需要人工切換到各步驟對應畫面後逐步測試。
7. 核對操作確實不會修改資料後，可選擇步驟按「審核加入唯讀白名單」，逐項確認。取消 Dry Run 後，按「單步執行選取步驟」或「從頭重播」。未核准的步驟會被視為可能修改資料，須在每次實際執行前另行確認授權。
8. 執行期間可按「緊急停止重播」，或將滑鼠移到主螢幕左上角觸發 PyAutoGUI FAILSAFE。停止會在目前圖片搜尋或桌面操作返回後生效。

如需反覆執行，勾選「反覆執行整個流程」，輸入**總執行次數**（2 至 1000 次）及**每輪間隔秒數**，再按「從頭重播」。間隔預設為 3 秒，可設定為非負數或小數；0 表示不額外等待。預設不勾選；單步執行不受此設定影響。每步原有的錄製間隔仍會保留。每輪重新執行畫面及授權檢查；如畫面未回到第一步所需狀態、發生錯誤或按下緊急停止，會停止後續執行。未加入唯讀白名單的步驟會在開始前提示本次總輪數並要求額外授權。Dry Run 不會推進畫面，跨畫面的流程可能無法連續模擬。

### 錄製限制與安全注意事項

- 鍵盤監聽只接收導覽鍵及用於辨識組合鍵的修飾鍵；文字鍵會在轉換為字元前過濾，不讀取或儲存密碼、一般文字或剪貼簿內容。僅錄製 Enter、Tab、Escape 及方向鍵；組合鍵與文字輸入不會重播。
- 滑鼠只記錄 ERP 前景視窗中、未被其他視窗遮住的完整點擊；修飾鍵搭配點擊不會記錄。偵測到拖曳會停止錄製；滑鼠滾輪及文字輸入不支援，依賴這些操作的流程不能完整重播。
- 重播每一步之前會檢查 ERP 視窗標題、大小、主螢幕解析度及該螢幕的 Windows 縮放比例，並比對該步指定的畫面標記。標記不存在、內容變更、畫面不符、點擊位置不在標記內或被遮擋時，流程會停止。
- 重播時若 ERP 視窗未立即切換至前景，會等待最多 10 秒；請在等待期間點選 ERP 視窗標題列，並關閉會遮擋表單的對話框。逾時仍無法確認前景就停止，不會操作。
- 標記圖片只能降低誤操作風險，**不能證明目前表單、欄位焦點或操作一定正確、唯讀**。尤其 Enter 可能提交資料；請在核准及實際執行前逐項人工確認。請選擇能唯一區分畫面的標記，不要使用通用「確定」按鈕作為唯一依據。
- 唯讀核准保存在專案內獨立的 `read_only_allowlist.json`，而不是錄製 JSON；步驟、視窗條件或標記圖片內容變更後，需重新審核。此檔是本機使用者的審核紀錄，並非防止有本機檔案權限者修改的安全邊界；可刪除該檔撤銷所有核准。
- 使用者指定的標記檔路徑會保存於 JSON；標記圖不會自動擷取或複製。JSON 不儲存文字輸入，但滑鼠座標、按鍵、視窗標題、圖片路徑及時間仍可能透露操作資訊，應妥善保護。

## 設定與安全限制

- `config.json` 的 `window_title_keywords` 是不區分大小寫的視窗標題比對字串；若公司環境使用其他標題，請調整關鍵字。
- 本工具會排除自己程序的視窗；若多個外部視窗符合關鍵字，會停止並要求設定更精確的標題。
- 尋找按鈕前會將 ERP 視窗切換至前景，請確保 Refresh Data 按鈕可見。
- 圖片搜尋及截圖使用 ERP 視窗在主螢幕上的可見區域；請將 ERP 視窗及 Refresh 按鈕移至主螢幕，不要最小化。
- `confidence` 範圍為 `0.5` 至 `1.0`；`timeout` 及 `wait.seconds` 上限為 120 秒。
- 每個流程步驟開始前會重新確認 ERP 視窗存在。找不到視窗、範本或發生例外時，流程即停止。
- Dry Run 預設開啟。僅在使用者明確取消勾選後，才執行辨識到的 Refresh 點擊。
- 原本 Refresh MVP JSON 白名單只包含 `find_and_click`、`wait` 和 `screenshot`；錄製 JSON 使用獨立介面及不同格式，不可互換。
- 截圖會存入 `screenshots`，檔名包含時間戳記；執行紀錄會存入 `logs\erp_automation.log`，檔案採輪替保存。

## 常見錯誤

| 狀況 | 處理方式 |
| --- | --- |
| 找不到 Oracle ERP 視窗 | 先登入並開啟 Java Forms；檢查視窗標題及 `window_title_keywords`。 |
| 找到多個符合條件的 ERP 視窗 | 關閉其他符合關鍵字的視窗，或修改 `window_title_keywords` 以精確識別目標。 |
| 找不到 `assets\refresh.png` | 擷取 Refresh Data 按鈕範本，放在設定指定的位置。 |
| 找不到 Refresh 按鈕 | 確認按鈕目前可見、範本未包含過多變動背景，並重新截圖；必要時微調 `confidence`，但勿低於 0.5。 |
| 範本大於 ERP 視窗可見區域 | 將 ERP 視窗移到主螢幕並展開，確認 Refresh 按鈕完整可見；必要時重新擷取按鈕範本。 |
| `confidence` 參數或 OpenCV 錯誤 | 確認已安裝 `requirements.txt` 的套件，尤其是 `opencv-python`。 |
| 找不到或無法截取螢幕畫面 | 確認程式在互動式 Windows 桌面工作階段執行，且 ERP 視窗沒有最小化或被其他桌面隔離。 |
| PyAutoGUI FAILSAFE 中止 | 將游標移離螢幕左上角後重新檢查 ERP 視窗和流程狀態，再由使用者決定是否重跑。 |
| 點擊後畫面沒有更新 | 確認表單和按鈕範本正確，增加 `wait.seconds`，並人工檢查 ERP 是否顯示錯誤或確認對話框。 |

Java Forms 版本、桌面縮放、遠端桌面及視窗樣式皆可能影響像素比對；正式使用前請先以 Dry Run 驗證範本。
