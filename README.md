# Modern Magic Mirror

一款以網頁實作的智慧魔鏡儀表板，整合天氣、空氣品質、行事曆、新聞、每日英文、系統狀態、語音對話與鏡頭人臉偵測，採復古黃銅深色玻璃風格介面。

> 線上示範：<https://modern-magic-mirror.onrender.com/>

## 目錄

- [功能總覽](#功能總覽)
- [系統架構](#系統架構)
- [專案結構](#專案結構)
- [快速開始](#快速開始)
- [部署（Render）](#部署render)
- [環境變數](#環境變數)
- [資料來源與快取](#資料來源與快取)
- [API](#api)
- [操作說明](#操作說明)
- [隱私與注意事項](#隱私與注意事項)
- [接上真實感測器（擴充）](#接上真實感測器擴充)
- [常見問題](#常見問題)
- [開發檢查](#開發檢查)

## 功能總覽

### 天氣與環境
- 台灣 20 縣市即時天氣：氣溫、體感、濕度、風速、陣風、日出日落
- 空氣品質（US AQI / PM2.5 / PM10 / O₃）與紫外線指數
- 逐時 9 小時溫度曲線、降雨機率與降雨/陣風峰值
- 4 種生活情境：居家、通勤、戶外、夜間，對應不同建議

### 生活資訊
- 今日／明日行事曆：支援新增、編輯、刪除（分類：工作、會議、健康、課業、生活、系統）
- 台灣／國際／科技三類新聞（RSS 聚合，失敗時自動回退備援資料）
- 每日英文單字／片語：音標、詞性、翻譯、例句與 3 張延伸字卡
- 室內溫濕度與舒適度（有感測資料時顯示實測，否則為估算）

### 語音與鏡頭
- 語音播報：播報所選城市的天氣重點（不含行程/新聞等其他內容）
- 語音對話：瀏覽器 `zh-TW` 語音辨識 + AI 回覆 + 語音朗讀
- 英文 TTS 口音切換：美式（`en-US`，預設）/ 英式（`en-GB`），可於鏡頭卡片右上角切換並記憶
- TTS 優化：中英混讀分段朗讀、過濾 IPA 音標與 Markdown 符號，並加入長文保活避免中途停住
- 鏡頭預覽：MediaPipe 人臉偵測；偵測到人臉時顯示並語音問候
- 城市、模式、鏡頭、主題、新聞分類、英文口音等設定儲存於瀏覽器 `localStorage`

### 系統與備援
- 伺服器 CPU / 記憶體 / 磁碟 / 延遲由 `psutil` 實測；裝置狀態為模擬資料
- 環境資料快取 10 分鐘，頁面回到前景時會檢查更新
- 外部 API 失敗時自動回退為 Demo / 備援資料，介面仍可操作

## 系統架構

```mermaid
flowchart LR
    subgraph B["瀏覽器 · index.html"]
        UI["儀表板 UI<br/>天氣 · 空品 · 行事曆 · 新聞 · 英文 · 系統"]
        Fetch["Fetch API Client"]
        Speech["Web Speech API<br/>語音辨識 / TTS"]
        Camera["getUserMedia + MediaPipe<br/>鏡頭與人臉偵測"]
        LS["localStorage<br/>城市 / 模式 / 主題 / 口音"]
    end

    subgraph S["Flask 後端 · app.py · :5000"]
        Router["REST API 路由"]
        Env["環境資料整合<br/>天氣 / 空品 / 評級 / 快取"]
        Cal["行事曆（記憶體）<br/>CRUD + 種子資料"]
        News["新聞聚合<br/>RSS + 備援"]
        Eng["每日英文<br/>Gemini / 題庫備援"]
        Sys["系統狀態<br/>psutil + 模擬裝置"]
        AI["對話 / 播報<br/>Gemini → Ollama → 規則備援"]
    end

    subgraph E["外部服務"]
        OM["Open-Meteo<br/>Forecast + Air Quality"]
        GM["Google Gemini API"]
        RSS["新聞 RSS<br/>Google News / BBC / iThome / TechNews"]
        CDN["jsDelivr CDN<br/>MediaPipe 模組"]
        OL["本機 Ollama（選用）"]
    end

    UI --> Fetch
    UI --> Speech
    UI --> Camera
    UI <--> LS
    Fetch -->|HTTP / JSON| Router
    Router -->|JSON| Fetch
    Camera -.->|載入模型| CDN
    Router --> Env --> OM
    Router --> Cal
    Router --> News --> RSS
    Router --> Eng --> GM
    Router --> Sys
    Router --> AI --> GM
    AI -.-> OL
```

### 資料流重點
- **環境資料**：前端呼叫 `/api/environment?city=...`，後端彙整 Open-Meteo 天氣/空品並快取 10 分鐘後回傳。
- **語音播報**：前端送出 `city` / `scene` / `weather`，後端產生天氣語音稿（Gemini → Ollama → 內建稿），前端以 SpeechSynthesis 朗讀。
- **語音對話**：前端送出訊息與畫面上下文，後端回覆文字（Gemini → 規則式備援），前端顯示並朗讀。
- **鏡頭人臉**：影像僅在瀏覽器端處理，不上傳後端；MediaPipe 於本機偵測人臉。

## 專案結構

| 檔案 | 說明 |
| --- | --- |
| `app.py` | Flask 後端：API 路由、快取、行事曆、新聞、英文、系統狀態、AI 對話/播報 |
| `index.html` | 前端單頁：儀表板 UI、API 串接、語音辨識/TTS、鏡頭與人臉偵測 |
| `requirements.txt` | Python 依賴套件 |
| `README.md` | 專案說明文件 |

## 快速開始

### 環境需求
- Python 3.10+（開發環境使用 Python 3.14）
- 建議使用 Chrome / Edge（需支援 Web Speech API、`getUserMedia`）
- 鏡頭/麥克風功能需在 `localhost` 或 HTTPS 環境
- 外部連線：Open-Meteo、新聞 RSS、Gemini API（選用）、jsDelivr CDN

### 安裝

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

- `google-genai`：選用；未安裝或未設定金鑰時，AI 功能會回退到備援方案。
- `psutil`：選用；未安裝時系統資源資訊會降級顯示。
- `gunicorn`：部署用，本機直接執行時不需要。

### 設定 Gemini（選用）

```powershell
$env:GEMINI_API_KEY = "你的_API_KEY"
python app.py
```

亦支援 `GOOGLE_API_KEY`。程式**以 `GEMINI_API_KEY` 優先**，未設定時才退回 `GOOGLE_API_KEY`——建議**只設定其中一個**，避免混淆。預設模型為 `gemini-3.5-flash-lite`，可用 `GEMINI_MODEL` 覆寫。

### 啟動

```powershell
python app.py
```

開啟 <http://localhost:5000>。

除錯模式：

```powershell
$env:FLASK_DEBUG = "1"
python app.py
```

## 部署（Render）

目前已部署於 Render：<https://modern-magic-mirror.onrender.com/>

部署設定：

| 項目 | 設定值 |
| --- | --- |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn app:app` |
| Environment Variables | `GEMINI_API_KEY`（或 `GOOGLE_API_KEY`）、`GEMINI_MODEL`（選用） |

- 部署時請使用 `gunicorn app:app`，而非 `python app.py`（後者固定使用 5000 埠）。若需明確綁定，可用 `gunicorn app:app --bind 0.0.0.0:$PORT`。
- Render 提供 HTTPS，鏡頭/麥克風功能可正常使用。
- 免費方案閒置一段時間後會休眠，首次喚醒可能較慢。

## 環境變數

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | 無 | Gemini API 金鑰（`GEMINI_API_KEY` 優先，建議只設一個） |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini 模型名稱 |
| `FLASK_DEBUG` | 未設定 | 設為 `1` 啟用 Flask debug 模式 |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | 本機 Ollama 位址（備援） |
| `OLLAMA_MODEL` | 自動偵測 | 指定 Ollama 模型名稱 |

## 資料來源與快取

- 天氣/逐時預報：[Open-Meteo Forecast API](https://open-meteo.com/en/docs)
- 空氣品質：[Open-Meteo Air Quality API](https://open-meteo.com/en/docs/air-quality-api)
- 新聞：Google News / BBC 中文 / iThome / TechNews RSS（失敗時使用備援新聞）
- AI：Google Gemini；播報失敗可回退本機 Ollama 或內建稿，對話失敗回退規則式回答
- 系統狀態：`psutil` 實測伺服器資源；室內溫濕度與裝置狀態為估算/模擬
- 行事曆：後端記憶體儲存，重啟後重置為種子資料
- 環境資料快取 10 分鐘；`force=1` 可略過快取

## API

| 方法 | 路徑 | 說明 |
| --- | --- | --- |
| `GET` | `/` | 回傳前端頁面 |
| `GET` | `/api/environment?city=Taipei` | 取得完整環境資料（天氣/空品/逐時/評級） |
| `GET` | `/api/weather?city=Taipei` | 取得精簡天氣欄位 |
| `GET` | `/api/calendar` | 取得今日/明日行程 |
| `POST` | `/api/calendar` | 新增行程 |
| `PUT` | `/api/calendar/<id>` | 更新行程 |
| `DELETE` | `/api/calendar/<id>` | 刪除行程 |
| `GET` | `/api/news?category=taiwan` | 取得新聞（`taiwan` / `world` / `tech`） |
| `GET` | `/api/english` | 取得每日英文（`force=1` 可強制刷新） |
| `GET` | `/api/system` | 取得系統/舒適度/裝置狀態 |
| `POST` | `/api/chat`（`/api/dialogue`） | 語音/文字對話 |
| `GET`/`POST` | `/api/advisory` | 產生天氣播報稿 |
| `POST` | `/api/generate_speech` | 產生語音稿（相容端點） |
| `GET`/`POST` | `/api/realtime/session` | 回傳 Realtime session 設定（目前前端未使用） |

### 對話請求範例

```json
{
  "message": "今天要帶傘嗎？",
  "scene": "home",
  "city": "Taichung",
  "weather": { "...": "可傳 /api/environment 的 data" },
  "agenda": { "items": [{ "day": "today", "time": "14:00", "title": "系統展示" }] }
}
```

回應範例：

```json
{
  "status": "success",
  "text": "台中今天多雲，降雨機率 20%，一般外出不用特別帶傘。",
  "ssml": "<speak>...</speak>",
  "sources": ["question", "weather", "clock", "agenda"]
}
```

### 播報請求範例

```json
{
  "scene": "home",
  "city": "Kaohsiung",
  "weather": { "...": "可傳 /api/environment 的 data" }
}
```

`/api/advisory` 僅輸出天氣重點（氣溫/體感/天況/降雨/紫外線/AQI 等），不包含行程與新聞。`city` 可傳 `app.py` 中 `CITY_COORDINATES` 的城市代碼（如 `Taipei`、`Taichung`）或中文名稱。

## 操作說明

- 城市可由下拉選單切換；情境可切換居家 / 通勤 / 戶外 / 夜間
- 行事曆可切換今日/明日，並新增、編輯、刪除行程
- 英文區會顯示每日單字/片語與例句；鏡頭卡右上角可切換英文口音（美式/英式）
- 點擊「語音播報」可播放/停止播報；點擊「開始對話」可進行語音問答
- 快捷鍵：`R` 重新整理、`V` 語音播報、`D` 語音對話、`C` 鏡頭開關、`T` 主題切換、`1-4` 切換情境

## 隱私與注意事項

- 鏡頭影像僅在瀏覽器本機處理，人臉偵測由前端 MediaPipe 完成，不會上傳到後端。
- MediaPipe 模組由 jsDelivr CDN 載入；若離線或 CDN 無法存取，鏡頭偵測功能可能受影響。
- 行事曆資料存於後端記憶體，伺服器重啟後會恢復為預設種子資料。
- 若 API 金鑰未設定或外部服務異常，系統會自動使用備援資料/規則回覆。

## 接上真實感測器（擴充）

目前 `/api/system` 由 `app.py` 的 `system_data()` 提供資料：室內溫濕度為估算（`sensors.source: "estimated"`），裝置狀態為模擬（`devices_source: "simulated"`）。前端只讀取 `/api/system` 的 JSON 來渲染，不需改 UI 結構；接真實感測器時保持欄位格式即可。

### 建議方式
1. **後端直接讀取（最簡單）**：在 `app.py` 的 `system_data()` 內改成讀取你的感測器來源（Serial/GPIO/HTTP/MQTT 橋接等），回傳相同欄位。
2. **感測器主動上報**：新增一個接收端點（例如 `POST /api/system/sensors`）儲存最新讀數，再讓 `system_data()` 讀取該值；適合 ESP32/Wi-Fi 感測器定時上報。

### `/api/system` 建議回傳格式

```json
{
  "sensors": { "temperature": 26.3, "humidity": 58, "source": "sensor" },
  "comfort": { "score": 82, "label": "舒適", "source": "sensor" },
  "server": { "status": "HEALTHY", "latency_ms": 1.2, "api": "ONLINE" },
  "devices": [
    { "name": "空氣清淨機", "status": "運轉中", "value": "良好" }
  ],
  "devices_source": "real",
  "updated_at": "2026-12-09 17:00:00"
}
```

> 前端判斷：`sensors.source` 若不是 `estimated`，畫面會顯示為實測值；`devices` 會依陣列內容直接顯示。

### 常見接法範例
- **ESP32 / Arduino + DHT22/SHT31**：MCU 讀取溫濕度後定時 `POST` JSON 到 Flask（同網段即可）；Flask 將最新值存到全域變數/檔案供 `/api/system` 回傳。
- **Raspberry Pi + GPIO 感測器**：在 `system_data()` 直接呼叫感測器套件讀值。
- **MQTT / Home Assistant**：用小型橋接程式訂閱 MQTT 主題，更新最新讀數；`system_data()` 從該快取讀取。

最小改動原則：先只替換 `sensors.temperature` / `sensors.humidity` / `sensors.source`，確認頁面顯示正常後，再接入真實裝置狀態。

## 常見問題

- **顯示 `DEMO DATA`**：環境 API 取得失敗，請檢查網路或重新整理。
- **鏡頭無法啟動**：確認使用 `localhost`/HTTPS，並允許瀏覽器攝影機權限。
- **沒有語音或辨識失敗**：確認瀏覽器支援 Web Speech API，並允許麥克風權限（Chrome/Edge 支援較完整）。
- **語音播到一半停止**：已加入長文保活與寬鬆 watchdog；若仍發生，請確認系統語音引擎/瀏覽器未限制背景播放。
- **Gemini 無回應**：確認 `GEMINI_API_KEY`（或 `GOOGLE_API_KEY`）與 `GEMINI_MODEL` 設定正確。
- **Port 被占用**：修改 `app.py` 最後一行的 `port=5000`。

## 開發檢查

```powershell
python -m py_compile app.py
```
