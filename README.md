# AUTOMATIONGRAVEDIGGER

**AUTOMATIONGRAVEDIGGER** is a beginner-friendly, open-source Python automation project that prepares images, writes AI captions/titles/descriptions/hashtags, and publishes posts to **Instagram**, **Facebook Page**, and **Pinterest** using only **official platform APIs** and **GitHub Actions**.

> **Originality Note:** This is an original project inspired by the general feature set of social automation tools such as alphapost.io. It does **not** copy any third-party code, UI assets, logos, or branding, and it uses **only official APIs** (Meta Graph API `v21.0`, Pinterest API `v5`, Cloudinary Upload API, and the official Google Gemini SDK `google-genai`).

> **AI Model Note:** Legacy `gemini-2.5-flash` is deprecated in the Gemini API, so the default model in this project is **`gemini-helium`** (fast, balanced, and token-efficient). You can also switch between different AI models (`gemini-helium`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemma-4-31b-it`, `gemma-4-26b-a4b-it`, or optional OpenAI/Groq/OpenRouter/Custom endpoints) directly from **`config.yaml`** or the **Streamlit dashboard**.

---

## Features

1. **Promotion Mode (Ad / Affiliate)**
   - Inputs: required link, required JPG/PNG image, campaign name, platform checkboxes (Instagram, Facebook, Pinterest), caption language (`English`, `Hindi`, or `Hinglish`), posting time (now or scheduled), posts per day, and selectable AI model.
   - Automatically puts the link **inside the caption text** (because Instagram captions are not clickable) and sets it as the **Pinterest destination link**.
2. **Image Post Mode (Instagram & Facebook)**
   - Inputs: JPG/PNG image and optional topic/keyword.
   - AI writes a title, caption, and **5 to 10 hashtags**.
3. **Pinterest Pin Mode**
   - Inputs: JPG/PNG image, optional destination link, board ID (from config or override), and topic.
   - AI writes a pin title (**max 100 characters**) and description (**max 500 characters**) with the link included.
4. **Safety & Reliability**
   - **Dry-run mode** (`dry_run: true` by default): prepares images, generates captions, and logs exact payloads with **all secrets masked** without posting.
   - **Image checks** (`modules/image_tools.py`): JPG/PNG only, PNG-to-JPG conversion, Instagram aspect ratio auto-fit (`4:5` to `1.91:1` via solid-background pad or center-crop), longest side max `1440 px`, file size max `8 MB`.
   - **Duplicate protection**: stores SHA-256 hash of `(image + platform + link)` in `data/posted_log.json` so the same post is never published twice.
   - **Daily safety limit**: default `5` posts per platform per day (`Asia/Kolkata` timezone).
   - **Retries**: up to 3 retries with increasing waits (`30s`, `60s`, `120s`).
   - **Isolation**: one platform failing never stops the other platforms.

---

## Project Structure

```text
AUTOMATIONGRAVEDIGGER/
├── README.md
├── requirements.txt
├── config.yaml
├── .gitignore
├── main.py
├── app.py
├── modules/
│   ├── __init__.py
│   ├── config_loader.py
│   ├── gemini_client.py
│   ├── image_tools.py
│   ├── host_image.py
│   ├── instagram.py
│   ├── facebook.py
│   ├── pinterest.py
│   ├── queue_manager.py
│   └── logger.py
├── data/
│   ├── queue.json
│   └── posted_log.json
├── media/
│   └── .gitkeep
├── logs/
│   └── app.log
└── .github/
    └── workflows/
        └── post.yml
```

---

## Step-by-Step Beginner Setup

### Step 1: Create a Meta Developer App
1. Go to [Meta for Developers](https://developers.facebook.com/) and log in with your Facebook account.
2. Click **My Apps** → **Create App**.
3. Choose **Business** (or **Other → Business**).
4. Name your app (for example, `MyAutoPoster`), enter your email, and click **Create App**.
5. Inside the app dashboard, add the **Facebook Login** / **Instagram** product if prompted.

### Step 2: Link Your Instagram Business Account to a Facebook Page
1. Make sure you have a **Facebook Page** (not just a personal profile).
2. Open the **Instagram** mobile app → **Settings** → **Account type and tools** → **Switch to professional account** → select **Business** (or Creator).
3. In Instagram, go to **Edit Profile** → **Page** and connect your Facebook Page.
4. Confirm the link inside **Meta Business Suite** or your Facebook Page **Settings → Linked Accounts → Instagram**.

### Step 3: Get a Long-Lived Page Access Token, `META_PAGE_ID`, and `IG_USER_ID`
1. Open the [Graph API Explorer](https://developers.facebook.com/tools/explorer/).
2. Select your Meta App on the right side.
3. Under **User or Page**, select **Get User Access Token** and grant permissions:
   - `pages_show_list`
   - `pages_read_engagement`
   - `pages_manage_posts`
   - `instagram_basic`
   - `instagram_content_publish`
4. Click **Generate Access Token** and approve the popup.
5. Exchange that short-lived token for a **long-lived User token** using Meta's **Access Token Debugger** (`Extend Access Token`).
6. In Graph API Explorer, run:
   ```text
   GET /me/accounts?fields=id,name,access_token,instagram_business_account
   ```
7. Copy:
   - Your Page's `id` → save as secret **`META_PAGE_ID`**
   - Your Page's `access_token` → save as secret **`META_PAGE_ACCESS_TOKEN`**
   - Your `instagram_business_account.id` → save as secret **`IG_USER_ID`**

> Tip: Never paste tokens into code or `config.yaml`.

### Step 4: Create a Pinterest Developer App and Board ID
1. Switch your Pinterest account to a **Pinterest Business account** (free in account settings).
2. Create a Board on Pinterest where pins should be posted (or use an existing board).
3. Go to [Pinterest Developers](https://developers.pinterest.com/) → **My Apps** → **Connect app**.
4. Fill in the app name, description, and privacy policy URL, then submit.
5. Generate an OAuth access token with scopes `boards:read` and `pins:write` → save as secret **`PINTEREST_ACCESS_TOKEN`**.
6. Find your Board ID by calling:
   ```text
   GET https://api.pinterest.com/v5/boards
   ```
   with header `Authorization: Bearer YOUR_PINTEREST_ACCESS_TOKEN`, then copy the board `id` → save as secret **`PINTEREST_BOARD_ID`**.

### Step 5: Get a Gemini API Key (and Optional Other AI Keys)
1. Visit [Google AI Studio](https://aistudio.google.com/).
2. Click **Get API key** → **Create API key**.
3. Copy the key → save as secret **`GEMINI_API_KEY`**.
4. *(Optional)* If you switch AI provider in `config.yaml` or the Streamlit Settings tab, add the matching secret:
   - `openai` → `OPENAI_API_KEY`
   - `groq` → `GROQ_API_KEY`
   - `openrouter` → `OPENROUTER_API_KEY`
   - `custom` → `CUSTOM_AI_API_KEY`

### Step 6: Set Up Cloudinary (Free Public Image Hosting for Meta & Pinterest)
1. Create a free account at [Cloudinary](https://cloudinary.com/).
2. From the Cloudinary Dashboard, copy your **Cloud Name** → save as secret **`CLOUDINARY_CLOUD_NAME`**.
3. Go to **Settings → Upload → Upload presets → Add upload preset**.
4. Set **Signing Mode** to **Unsigned**, give it a name (e.g. `autopost_unsigned`), and click **Save**.
5. Save that preset name as secret **`CLOUDINARY_UPLOAD_PRESET`**.

### Step 7: Create the GitHub Repository
1. Go to [GitHub](https://github.com/new) and create a new repository named **`AUTOMATIONGRAVEDIGGER`**.
2. Choose **Private** (recommended while testing).
3. Upload or push all files from this folder to the repository:
   ```bash
   git init
   git add .
   git commit -m "Initial commit: AUTOMATIONGRAVEDIGGER"
   git branch -M main
   git remote add origin https://github.com/<YOUR_USERNAME>/AUTOMATIONGRAVEDIGGER.git
   git push -u origin main
   ```

### Step 8: Add GitHub Secrets
1. Open your GitHub repository.
2. Go to **Settings → Secrets and variables → Actions**.
3. Click **New repository secret** and add each of these **exact** names:

| Secret Name | Required For |
| --- | --- |
| `GEMINI_API_KEY` | AI titles, captions, descriptions, and hashtags |
| `META_PAGE_ACCESS_TOKEN` | Instagram & Facebook Page publishing |
| `META_PAGE_ID` | Facebook Page photo publishing |
| `IG_USER_ID` | Instagram Business/Creator publishing |
| `PINTEREST_ACCESS_TOKEN` | Pinterest API v5 pin creation |
| `PINTEREST_BOARD_ID` | Default Pinterest board |
| `CLOUDINARY_CLOUD_NAME` | Uploading public JPG images |
| `CLOUDINARY_UPLOAD_PRESET` | Unsigned Cloudinary upload preset |

*(Optional if you change AI provider: `OPENAI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CUSTOM_AI_API_KEY`.)*

---

## Running Locally (Streamlit Dashboard)

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
streamlit run app.py
```

When you add posts from the dashboard, remember to **commit and push** `media/` and `data/queue.json` to GitHub so GitHub Actions sees the new queued items!

To run the queue processor directly from the terminal:
```bash
# Safe dry-run preview (does not publish)
python main.py --dry-run

# Process using config.yaml dry_run setting
python main.py

# Process only one specific item ID
python main.py --only-id abc123def0
```

---

## 3-Step Test Plan

1. **Step 1 — Dry-Run Test (Safe):**
   - Keep `dry_run: true` in `config.yaml`.
   - Add one test post using `streamlit run app.py` (or add an item to `data/queue.json`).
   - Run `python main.py --dry-run` (or trigger **Actions → AUTOMATIONGRAVEDIGGER Auto Post → Run workflow** with `dry_run = true`).
   - Inspect `logs/app.log` and confirm the image dimensions, caption, link, and **masked** payloads look right.

2. **Step 2 — Publish One Test Image per Platform Manually:**
   - Set `dry_run: false` in `config.yaml` and push.
   - Test **one** image on **Facebook Page**, **one** on **Instagram**, and **one** on **Pinterest** using `--only-id <ID>` or a single-platform queue item.
   - Verify each post appears live with the right image, caption, hashtags, and clickable link (on Facebook & Pinterest) / visible link (on Instagram).

3. **Step 3 — Enable the Hourly Workflow:**
   - Once all 3 test posts succeed, leave `dry_run: false` in `config.yaml`.
   - GitHub Actions runs automatically every hour (`cron: "0 * * * *"`), processes due pending items, commits updated `data/queue.json`, `data/posted_log.json`, and `logs/app.log`, and enforces daily limits and duplicate protection.

---

## Honest Limits & Important Notes

- **App Review Requirements:** Meta (Instagram/Facebook) and Pinterest may let your app post only to your **own / developer-role accounts** while in Development/Sandbox mode. Posting for *other people's* accounts usually requires formal **App Review** and business verification.
- **Token Expiration:** Access tokens expire (sometimes every 60 days for Meta or sooner depending on app configuration, and Pinterest tokens also expire unless refreshed). Renew expired tokens and update the matching GitHub Secrets.
- **API Changes Over Time:** Meta Graph API and Pinterest API versions change periodically. You can update version strings in one place under `api_versions:` in `config.yaml`.
- **Platform Rules & Rate Limits:** Respect spam rules on Instagram, Facebook, and Pinterest. Keep `max_posts_per_day` conservative (default `5`) and avoid posting raw spammy affiliate links repeatedly.
- **GitHub Actions Cron Timing:** GitHub's free hourly schedule can occasionally run several minutes late depending on runner load.

---

## Quick Troubleshooting

| Issue | Likely Cause & Fix |
| --- | --- |
| `Missing ... environment variable` | Secret name typo in GitHub **Settings → Secrets and variables → Actions**. |
| `Instagram step 1 failed` | Image URL unreachable or `IG_USER_ID` is not an Instagram Business/Creator ID linked to the Page. |
| `Facebook failed (HTTP 400/403)` | Token missing `pages_manage_posts` permission or expired token. |
| `Pinterest failed: invalid board id` | Verify `PINTEREST_BOARD_ID` using `GET /v5/boards` with your token. |
| AI falls back to template caption | `GEMINI_API_KEY` missing/invalid, rate limit hit, or model name invalid — check `logs/app.log`. |
| Duplicate post skipped | Same image + platform + link hash is already in `data/posted_log.json`. |
