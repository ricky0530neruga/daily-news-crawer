# 每日產業新聞摘要（一天兩次寄到信箱）

每天台灣時間約 08:07、18:07，自動抓取「半導體／金融市場／國際重大事件」的新聞，
用 Gemini 免費模型整理成摘要，寄到你的 Gmail。跑在 GitHub Actions 上，電腦不用開機。

## 檔案

| 檔案 | 用途 |
|---|---|
| `main.py` | 主程式：抓 RSS → 去重 → Gemini 分析 → 寄信 |
| `config.yaml` | 主題、關鍵字、模型名稱（換產業只改這個） |
| `requirements.txt` | Python 套件 |
| `.github/workflows/digest.yml` | 排程設定（一天兩次） |

## 設定步驟（約 15 分鐘）

### 1. 取得 Gemini API 金鑰（免費）
1. 打開 https://aistudio.google.com/apikey
2. 用 Google 帳號登入，按「Create API key」
3. 複製金鑰（先不要貼到任何公開的地方）

### 2. 取得 Gmail 應用程式密碼
1. Google 帳戶 → 安全性 → 開啟「兩步驟驗證」
2. 到 https://myaccount.google.com/apppasswords 建立應用程式密碼（名稱隨意）
3. 複製那組 16 碼密碼（這不是你的 Gmail 登入密碼）

### 3. 建立 GitHub repo
1. 在 GitHub 新增 repo，**建議選 Private**
2. 把這個資料夾的所有檔案上傳（注意 `.github/workflows/digest.yml` 要保留資料夾結構）
   - 手機操作較麻煩，建議用電腦網頁版的「Add file → Upload files」，或直接把整個資料夾拖進去

### 4. 設定 Secrets
repo 的 Settings → Secrets and variables → Actions → New repository secret，新增：

| 名稱 | 內容 |
|---|---|
| `GEMINI_API_KEY` | 步驟 1 的金鑰 |
| `GMAIL_USER` | 你的 Gmail 地址 |
| `GMAIL_APP_PASSWORD` | 步驟 2 的 16 碼密碼 |
| `MAIL_TO` | 收信地址（可多個，用逗號分隔；不設就寄給自己） |

### 5. 手動測試
到 repo 的 Actions 分頁 → Daily News Digest → Run workflow。
約 1～2 分鐘後信箱應該收到信。沒收到就點進該次執行看日誌。

之後就會自動在每天 08:07 與 18:07（台灣時間）執行。

## 本機測試（可選）

```bash
pip install -r requirements.txt
python main.py --no-llm     # 只測抓新聞，輸出 preview.html
export GEMINI_API_KEY=你的金鑰
python main.py --dry-run    # 含 AI 分析，但不寄信
```

## 常見調整

- **換關鍵字／主題**：改 `config.yaml` 的 `topics`，格式照現有的抄即可。
- **改寄信時間**：改 `digest.yml` 的 cron。cron 用 UTC，台灣時間減 8 小時。
  例如台灣 07:30 → `30 23 * * *`（前一天 UTC 23:30）。
- **模型改名或被停用**：改 `config.yaml` 的 `model` / `fallback_model`，
  可用名稱看 https://ai.google.dev/gemini-api/docs/pricing 。
- **主模型失敗**：程式會自動換 `fallback_model`；兩個都失敗，仍會寄出原始標題列表。

## 限制（先知道比較好）

- **分析依據是新聞標題與來源，不是全文。** Google News 的連結是轉址，
  抓全文容易被擋，所以我讓模型只根據標題推論，並要求區分「事實」與「推論」。
  需要深入的事件請點信裡的原始連結。
- **免費層的資料可能被 Google 用來改進產品**（Gemini 免費層條款）。
  新聞標題是公開資訊所以問題不大，但不要把私人資料丟進去。
- **免費額度與模型名稱會變動。** 這支程式一天只呼叫 2 次，遠低於一般免費額度。
- **GitHub 排程可能延遲幾分鐘到十幾分鐘**，偶爾高峰時會跳過一次。
- 公開 repo 若 60 天沒有任何活動，GitHub 會自動停用排程（Actions 頁面可手動重新啟用）；私人 repo 不受此限制，但要注意每月 2,000 分鐘免費額度（這支每次約 1～2 分鐘，用不完）。
- 內容僅為資訊整理，**不構成投資建議**。
