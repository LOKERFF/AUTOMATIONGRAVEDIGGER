"""AUTOMATIONGRAVEDIGGER Streamlit Dashboard.

Run locally with:
    streamlit run app.py
"""

from __future__ import annotations

import uuid
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Any

import streamlit as st

from main import process_queue
from modules.config_loader import (
    AI_PROVIDER_PRESETS,
    check_secrets_status,
    get_timezone,
    load_config,
    now_in_timezone,
    save_config,
)
from modules.gemini_client import (
    PINTEREST_DESCRIPTION_LIMIT,
    PINTEREST_TITLE_LIMIT,
    generate_post_copy,
)
from modules.image_tools import ImageValidationError, validate_and_process_image
from modules.logger import read_recent_logs
from modules.queue_manager import (
    PROJECT_ROOT,
    add_queue_item,
    count_posts_today,
    create_queue_item,
    delete_queue_item,
    load_posted_log,
    load_queue,
    reset_queue_item,
)

MEDIA_DIR = PROJECT_ROOT / "media"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def _save_uploaded_image(uploaded_file: Any) -> str:
    """Save a Streamlit UploadedFile into media/ and return relative path."""
    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in (".jpg", ".jpeg", ".png"):
        raise ImageValidationError("Only JPG and PNG images are allowed.")
    filename = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{suffix}"
    dest = MEDIA_DIR / filename
    dest.write_bytes(uploaded_file.getvalue())
    return f"media/{filename}"


def _render_ai_model_picker(cfg: dict[str, Any], key_prefix: str) -> tuple[str, str]:
    """Allow selecting any AI provider & model per post (or inherit default)."""
    ai_cfg = cfg.get("ai", {})
    default_provider = str(ai_cfg.get("provider", "gemini"))
    default_model = str(ai_cfg.get("model", "gemini-helium"))

    provider_keys = list(AI_PROVIDER_PRESETS.keys())
    default_idx = provider_keys.index(default_provider) if default_provider in provider_keys else 0

    col1, col2, col3 = st.columns([1.2, 1.4, 1.4])
    with col1:
        provider = st.selectbox(
            "AI Provider",
            options=provider_keys,
            index=default_idx,
            format_func=lambda k: AI_PROVIDER_PRESETS[k]["label"],
            key=f"{key_prefix}_provider",
        )
    models = list(AI_PROVIDER_PRESETS[provider]["models"])
    if provider == default_provider and default_model not in models:
        models.insert(0, default_model)
    model_idx = models.index(default_model) if (provider == default_provider and default_model in models) else 0

    with col2:
        selected_model = st.selectbox(
            "AI Model",
            options=models + ["Custom..."],
            index=model_idx,
            key=f"{key_prefix}_model_select",
        )
    with col3:
        if selected_model == "Custom...":
            custom_model = st.text_input(
                "Custom Model ID",
                value=default_model if provider == default_provider else "",
                placeholder="e.g. gemini-4-neon",
                key=f"{key_prefix}_custom_model",
            )
            final_model = custom_model.strip() or models[0]
        else:
            final_model = selected_model
            st.caption(f"Required secret: `{AI_PROVIDER_PRESETS[provider]['env_key']}`")

    return provider, final_model


def _render_schedule_picker(tz_name: str, key_prefix: str) -> str:
    """Return ISO timestamp string if Scheduled, or empty string for Now."""
    mode = st.radio(
        "Posting Time",
        options=["Post now (next runner cycle)", "Schedule for later"],
        horizontal=True,
        key=f"{key_prefix}_sched_mode",
    )
    if mode == "Post now (next runner cycle)":
        return ""

    now_local = now_in_timezone(tz_name)
    c1, c2 = st.columns(2)
    with c1:
        chosen_date = st.date_input("Date", value=now_local.date(), key=f"{key_prefix}_sched_date")
    with c2:
        chosen_time = st.time_input(
            f"Time ({tz_name})",
            value=dtime(hour=now_local.hour, minute=0),
            key=f"{key_prefix}_sched_time",
        )
    tz = get_timezone(tz_name)
    scheduled_dt = datetime.combine(chosen_date, chosen_time, tzinfo=tz)
    return scheduled_dt.isoformat()


def _preview_and_store_copy(
    *,
    session_key: str,
    mode: str,
    topic: str,
    campaign_name: str,
    link: str,
    language: str,
    hashtag_count: int,
    ai_provider: str,
    ai_model: str,
    cfg: dict[str, Any],
) -> None:
    with st.spinner(f"Generating copy with {ai_provider}/{ai_model}..."):
        result = generate_post_copy(
            mode=mode,
            topic=topic,
            campaign_name=campaign_name,
            link=link,
            language=language,
            hashtag_count=hashtag_count,
            ai_provider=ai_provider,
            ai_model=ai_model,
            custom_base_url=str(cfg.get("ai", {}).get("custom_base_url", "")),
            temperature=float(cfg.get("ai", {}).get("temperature", 0.7)),
        )
    st.session_state[session_key] = result
    if result.get("source") == "fallback":
        st.warning("AI key missing or response failed — loaded a safe fallback caption. You can edit it below.")
    else:
        st.success(f"Draft generated using `{result.get('source')}`.")


def _render_header(cfg: dict[str, Any]) -> None:
    st.set_page_config(
        page_title="AUTOMATIONGRAVEDIGGER",
        page_icon="⚡",
        layout="wide",
    )
    st.title("⚡ AUTOMATIONGRAVEDIGGER")
    st.caption(
        "Original social media automation studio for Instagram, Facebook Page & Pinterest — "
        "powered by official APIs, selectable AI models, and GitHub Actions."
    )

    dry_run = bool(cfg.get("dry_run", True))
    ai_cfg = cfg.get("ai", {})
    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Run Mode", "DRY-RUN (Safe)" if dry_run else "LIVE PUBLISHING")
    m2.metric("Default AI Model", f"{ai_cfg.get('provider', 'gemini')} / {ai_cfg.get('model', 'gemini-helium')}")
    m3.metric("Timezone", tz_name)
    m4.metric("Pending Queue", sum(1 for i in load_queue() if i.get("status") == "pending"))


def _tab_promotion(cfg: dict[str, Any]) -> None:
    st.subheader("🚀 Promotion Mode (Ad / Affiliate Post)")
    st.write("Link is automatically included inside the caption (Instagram-safe) and set as the Pinterest destination link.")

    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    default_lang = str(cfg.get("language", "English"))
    lang_options = ["English", "Hindi", "Hinglish"]
    default_lang_idx = lang_options.index(default_lang) if default_lang in lang_options else 0

    col_left, col_right = st.columns([1.2, 1])
    with col_left:
        link = st.text_input(
            "Ad / Affiliate Link (required)",
            placeholder="https://example.com/product?ref=you",
            key="promo_link",
        )
        campaign_name = st.text_input(
            "Campaign Name",
            placeholder="Summer Gadget Deal",
            key="promo_campaign",
        )
        topic = st.text_input(
            "Extra Product Note / Keyword (optional)",
            placeholder="Wireless earbuds under 1500, long battery life",
            key="promo_topic",
        )
        language = st.selectbox("Caption Language", lang_options, index=default_lang_idx, key="promo_lang")

    with col_right:
        uploaded_img = st.file_uploader(
            "Upload Image (JPG or PNG, required)",
            type=["jpg", "jpeg", "png"],
            key="promo_image",
        )
        if uploaded_img:
            st.image(uploaded_img, caption="Preview", use_container_width=True)

    st.markdown("**Select Platforms**")
    p1, p2, p3 = st.columns(3)
    use_ig = p1.checkbox("Instagram", value=bool(cfg["platforms"].get("instagram", True)), key="promo_ig")
    use_fb = p2.checkbox("Facebook Page", value=bool(cfg["platforms"].get("facebook", True)), key="promo_fb")
    use_pin = p3.checkbox("Pinterest", value=bool(cfg["platforms"].get("pinterest", True)), key="promo_pin")

    posts_per_day = st.number_input(
        "Posts per day target",
        min_value=1,
        max_value=int(cfg.get("max_posts_per_day", 5)),
        value=1,
        key="promo_ppd",
    )
    board_override = ""
    if use_pin:
        board_override = st.text_input(
            "Pinterest Board ID (optional override; blank uses config/secret)",
            value=str(cfg.get("pinterest", {}).get("default_board_id", "")),
            key="promo_board",
        )

    ai_provider, ai_model = _render_ai_model_picker(cfg, "promo")
    scheduled_at = _render_schedule_picker(tz_name, "promo")

    if st.button("✨ Generate AI Caption Preview", key="promo_gen_btn"):
        if not link.strip():
            st.error("Please enter an ad or affiliate link first.")
        else:
            _preview_and_store_copy(
                session_key="promo_draft",
                mode="promotion",
                topic=topic or campaign_name,
                campaign_name=campaign_name,
                link=link.strip(),
                language=language,
                hashtag_count=int(cfg.get("hashtag_count", 7)),
                ai_provider=ai_provider,
                ai_model=ai_model,
                cfg=cfg,
            )

    draft = st.session_state.get("promo_draft", {})
    with st.expander("Review / Edit Generated Text", expanded=bool(draft)):
        caption_val = st.text_area(
            "Caption (must include link)",
            value=str(draft.get("caption", "")),
            height=130,
            key="promo_caption_edit",
        )
        title_val = st.text_input(
            "Pinterest Title (max 100 chars)",
            value=str(draft.get("title", "")),
            max_chars=PINTEREST_TITLE_LIMIT,
            key="promo_title_edit",
        )
        desc_val = st.text_area(
            "Pinterest Description (max 500 chars)",
            value=str(draft.get("description", "")),
            max_chars=PINTEREST_DESCRIPTION_LIMIT,
            height=90,
            key="promo_desc_edit",
        )
        tags_val = st.text_input(
            "Hashtags (space-separated)",
            value=" ".join(draft.get("hashtags", [])),
            key="promo_tags_edit",
        )

    if st.button("➕ Add Promotion to Queue", type="primary", key="promo_add_btn"):
        platforms = [p for p, ok in (("instagram", use_ig), ("facebook", use_fb), ("pinterest", use_pin)) if ok]
        if not link.strip():
            st.error("Ad / affiliate link is required.")
        elif not uploaded_img:
            st.error("Please upload a JPG or PNG image.")
        elif not platforms:
            st.error("Select at least one platform.")
        else:
            try:
                rel_path = _save_uploaded_image(uploaded_img)
                validate_and_process_image(
                    PROJECT_ROOT / rel_path,
                    enforce_instagram_ratio=("instagram" in platforms),
                    image_config=cfg.get("image", {}),
                )
                hashtags = [t for t in tags_val.split() if t.startswith("#")]
                item = create_queue_item(
                    mode="promotion",
                    platforms=platforms,
                    image_path=rel_path,
                    link=link.strip(),
                    caption=caption_val,
                    title=title_val,
                    description=desc_val,
                    hashtags=hashtags,
                    topic=topic.strip(),
                    campaign_name=campaign_name.strip(),
                    language=language,
                    board_id=board_override.strip(),
                    scheduled_at=scheduled_at,
                    posts_per_day=int(posts_per_day),
                    ai_provider=ai_provider,
                    ai_model=ai_model,
                    tz_name=tz_name,
                )
                add_queue_item(item)
                st.session_state.pop("promo_draft", None)
                st.success(f"Added Promotion item `{item['id']}` to `data/queue.json`!")
            except ImageValidationError as exc:
                st.error(f"Image check failed: {exc}")


def _tab_image_post(cfg: dict[str, Any]) -> None:
    st.subheader("🖼️ Image Post Mode (Instagram & Facebook)")
    st.write("Upload an image and let AI write the title, caption, and 5 to 10 hashtags.")

    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    default_lang = str(cfg.get("language", "English"))
    lang_options = ["English", "Hindi", "Hinglish"]
    default_lang_idx = lang_options.index(default_lang) if default_lang in lang_options else 0

    col_left, col_right = st.columns([1.2, 1])
    with col_left:
        topic = st.text_input(
            "Topic or Keyword (optional)",
            placeholder="Morning coffee routine, productivity tips",
            key="img_topic",
        )
        language = st.selectbox("Caption Language", lang_options, index=default_lang_idx, key="img_lang")
        hashtag_count = st.slider(
            "Number of Hashtags",
            min_value=5,
            max_value=10,
            value=max(5, min(10, int(cfg.get("hashtag_count", 7)))),
            key="img_tag_count",
        )
        p1, p2 = st.columns(2)
        use_ig = p1.checkbox("Instagram", value=bool(cfg["platforms"].get("instagram", True)), key="img_ig")
        use_fb = p2.checkbox("Facebook Page", value=bool(cfg["platforms"].get("facebook", True)), key="img_fb")

    with col_right:
        uploaded_img = st.file_uploader(
            "Upload Image (JPG or PNG, required)",
            type=["jpg", "jpeg", "png"],
            key="img_upload",
        )
        if uploaded_img:
            st.image(uploaded_img, caption="Preview", use_container_width=True)

    ai_provider, ai_model = _render_ai_model_picker(cfg, "img")
    scheduled_at = _render_schedule_picker(tz_name, "img")

    if st.button("✨ Generate AI Caption Preview", key="img_gen_btn"):
        _preview_and_store_copy(
            session_key="img_draft",
            mode="image_post",
            topic=topic.strip() or "Visual post",
            campaign_name="",
            link="",
            language=language,
            hashtag_count=int(hashtag_count),
            ai_provider=ai_provider,
            ai_model=ai_model,
            cfg=cfg,
        )

    draft = st.session_state.get("img_draft", {})
    with st.expander("Review / Edit Generated Text", expanded=bool(draft)):
        title_val = st.text_input("Title", value=str(draft.get("title", "")), key="img_title_edit")
        caption_val = st.text_area("Caption", value=str(draft.get("caption", "")), height=130, key="img_caption_edit")
        tags_val = st.text_input(
            "Hashtags (space-separated)",
            value=" ".join(draft.get("hashtags", [])),
            key="img_tags_edit",
        )

    if st.button("➕ Add Image Post to Queue", type="primary", key="img_add_btn"):
        platforms = [p for p, ok in (("instagram", use_ig), ("facebook", use_fb)) if ok]
        if not uploaded_img:
            st.error("Please upload a JPG or PNG image.")
        elif not platforms:
            st.error("Select Instagram and/or Facebook Page.")
        else:
            try:
                rel_path = _save_uploaded_image(uploaded_img)
                validate_and_process_image(
                    PROJECT_ROOT / rel_path,
                    enforce_instagram_ratio=("instagram" in platforms),
                    image_config=cfg.get("image", {}),
                )
                hashtags = [t for t in tags_val.split() if t.startswith("#")]
                item = create_queue_item(
                    mode="image_post",
                    platforms=platforms,
                    image_path=rel_path,
                    caption=caption_val,
                    title=title_val,
                    hashtags=hashtags,
                    topic=topic.strip(),
                    language=language,
                    scheduled_at=scheduled_at,
                    ai_provider=ai_provider,
                    ai_model=ai_model,
                    tz_name=tz_name,
                )
                add_queue_item(item)
                st.session_state.pop("img_draft", None)
                st.success(f"Added Image Post `{item['id']}` to `data/queue.json`!")
            except ImageValidationError as exc:
                st.error(f"Image check failed: {exc}")


def _tab_pinterest(cfg: dict[str, Any]) -> None:
    st.subheader("📌 Pinterest Pin Mode")
    st.write("AI creates a pin title (max 100 characters) and description (max 500 characters) with your link.")

    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    default_lang = str(cfg.get("language", "English"))
    lang_options = ["English", "Hindi", "Hinglish"]
    default_lang_idx = lang_options.index(default_lang) if default_lang in lang_options else 0

    col_left, col_right = st.columns([1.2, 1])
    with col_left:
        topic = st.text_input(
            "Pin Topic / Keyword (required)",
            placeholder="Minimalist desk setup ideas",
            key="pin_topic",
        )
        link = st.text_input(
            "Destination Link (optional)",
            placeholder="https://yourblog.com/desk-setup",
            key="pin_link",
        )
        saved_boards = cfg.get("pinterest", {}).get("saved_boards", []) or []
        board_options = [""] + [f"{b.get('name', 'Board')} ({b.get('id', '')})" for b in saved_boards if b.get("id")]
        selected_board_label = st.selectbox("Saved Board (optional)", options=board_options, key="pin_board_pick")
        picked_id = ""
        if selected_board_label:
            picked_id = selected_board_label.rsplit("(", 1)[-1].rstrip(")").strip()
        board_id = st.text_input(
            "Board ID",
            value=picked_id or str(cfg.get("pinterest", {}).get("default_board_id", "")),
            placeholder="Leave blank to use PINTEREST_BOARD_ID secret",
            key="pin_board_id",
        )
        language = st.selectbox("Pin Language", lang_options, index=default_lang_idx, key="pin_lang")

    with col_right:
        uploaded_img = st.file_uploader(
            "Upload Pin Image (JPG or PNG, required)",
            type=["jpg", "jpeg", "png"],
            key="pin_upload",
        )
        if uploaded_img:
            st.image(uploaded_img, caption="Preview", use_container_width=True)

    ai_provider, ai_model = _render_ai_model_picker(cfg, "pin")
    scheduled_at = _render_schedule_picker(tz_name, "pin")

    if st.button("✨ Generate AI Pin Copy Preview", key="pin_gen_btn"):
        if not topic.strip():
            st.error("Please enter a topic for the Pinterest pin.")
        else:
            _preview_and_store_copy(
                session_key="pin_draft",
                mode="pinterest_pin",
                topic=topic.strip(),
                campaign_name="",
                link=link.strip(),
                language=language,
                hashtag_count=int(cfg.get("hashtag_count", 7)),
                ai_provider=ai_provider,
                ai_model=ai_model,
                cfg=cfg,
            )

    draft = st.session_state.get("pin_draft", {})
    with st.expander("Review / Edit Pin Title & Description", expanded=bool(draft)):
        title_val = st.text_input(
            f"Pin Title (max {PINTEREST_TITLE_LIMIT} chars)",
            value=str(draft.get("title", "")),
            max_chars=PINTEREST_TITLE_LIMIT,
            key="pin_title_edit",
        )
        desc_val = st.text_area(
            f"Pin Description (max {PINTEREST_DESCRIPTION_LIMIT} chars)",
            value=str(draft.get("description", "")),
            max_chars=PINTEREST_DESCRIPTION_LIMIT,
            height=120,
            key="pin_desc_edit",
        )

    if st.button("➕ Add Pinterest Pin to Queue", type="primary", key="pin_add_btn"):
        if not uploaded_img:
            st.error("Please upload a JPG or PNG image.")
        elif not topic.strip():
            st.error("Please enter a topic.")
        else:
            try:
                rel_path = _save_uploaded_image(uploaded_img)
                validate_and_process_image(
                    PROJECT_ROOT / rel_path,
                    enforce_instagram_ratio=False,
                    image_config=cfg.get("image", {}),
                )
                item = create_queue_item(
                    mode="pinterest_pin",
                    platforms=["pinterest"],
                    image_path=rel_path,
                    link=link.strip(),
                    caption=desc_val,
                    title=title_val,
                    description=desc_val,
                    topic=topic.strip(),
                    language=language,
                    board_id=board_id.strip(),
                    scheduled_at=scheduled_at,
                    ai_provider=ai_provider,
                    ai_model=ai_model,
                    tz_name=tz_name,
                )
                add_queue_item(item)
                st.session_state.pop("pin_draft", None)
                st.success(f"Added Pinterest Pin `{item['id']}` to `data/queue.json`!")
            except ImageValidationError as exc:
                st.error(f"Image check failed: {exc}")


def _tab_queue(cfg: dict[str, Any]) -> None:
    st.subheader("📋 Queue & Activity Logs")
    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    items = load_queue()
    posted_log = load_posted_log()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Pending", sum(1 for x in items if x.get("status") == "pending"))
    c2.metric("Posted", sum(1 for x in items if x.get("status") == "posted"))
    c3.metric("Failed", sum(1 for x in items if x.get("status") == "failed"))
    c4.metric(
        "Today (IG / FB / Pin)",
        f"{count_posts_today('instagram', tz_name=tz_name)} / "
        f"{count_posts_today('facebook', tz_name=tz_name)} / "
        f"{count_posts_today('pinterest', tz_name=tz_name)}",
    )

    b1, b2, _ = st.columns([1.2, 1.2, 2])
    if b1.button("🧪 Run Queue Now (Dry-Run)", key="run_dry_btn"):
        with st.spinner("Running dry-run..."):
            res = process_queue(force_dry_run=True)
        st.info(f"Dry-run done: processed={res['processed']}, ok={res['posted']}, failed={res['failed']}, skipped={res['skipped']}")
        st.rerun()

    if b2.button("🚀 Run Queue Now (Uses config dry_run)", key="run_live_btn"):
        with st.spinner("Processing queue..."):
            res = process_queue(force_dry_run=False)
        st.success(f"Finished: processed={res['processed']}, ok={res['posted']}, failed={res['failed']}, skipped={res['skipped']}")
        st.rerun()

    status_filter = st.selectbox("Filter by status", ["all", "pending", "posted", "failed"], key="queue_filter")
    filtered = [x for x in items if status_filter == "all" or x.get("status") == status_filter]

    if not filtered:
        st.info("No queue items match this filter yet.")
    else:
        for item in reversed(filtered):
            header = (
                f"[{str(item.get('status', 'pending')).upper()}] "
                f"{item.get('id')} • {item.get('mode')} • "
                f"{', '.join(item.get('platforms', []))}"
            )
            with st.expander(header):
                col_img, col_info = st.columns([1, 2.5])
                img_path = PROJECT_ROOT / str(item.get("image_path", ""))
                with col_img:
                    if img_path.exists():
                        st.image(str(img_path), use_container_width=True)
                    else:
                        st.warning("Image missing")
                with col_info:
                    st.write(f"**Created:** `{item.get('created_at', '')}`")
                    if item.get("scheduled_at"):
                        st.write(f"**Scheduled:** `{item.get('scheduled_at')}`")
                    if item.get("ai_model"):
                        st.write(f"**Selected AI:** `{item.get('ai_provider')}/{item.get('ai_model')}`")
                    if item.get("link"):
                        st.write(f"**Link:** {item.get('link')}")
                    if item.get("title"):
                        st.write(f"**Title:** {item.get('title')}")
                    if item.get("caption"):
                        st.write(f"**Caption:** {item.get('caption')}")
                    st.write(f"**Attempts:** `{item.get('attempts', 0)}`")
                    if item.get("last_error"):
                        st.error(f"Last error: {item.get('last_error')}")
                    if item.get("platform_results"):
                        st.json(item.get("platform_results"))

                    act1, act2, _ = st.columns([1, 1, 3])
                    if act1.button("Retry / Reset", key=f"reset_{item['id']}"):
                        reset_queue_item(str(item["id"]))
                        st.rerun()
                    if act2.button("Delete", key=f"del_{item['id']}"):
                        delete_queue_item(str(item["id"]))
                        st.rerun()

    st.divider()
    st.markdown(f"**Duplicate Protection Log** (`{len(posted_log)}` published records in `data/posted_log.json`)")
    st.markdown("**Recent Logs (`logs/app.log`)**")
    st.code(read_recent_logs(120), language="text")


def _tab_settings(cfg: dict[str, Any]) -> None:
    st.subheader("⚙️ Settings (`config.yaml`)")
    st.write("Edit automation rules, safety limits, and switch between different AI models safely.")

    with st.form("settings_form"):
        st.markdown("### 1. Platforms")
        c1, c2, c3 = st.columns(3)
        ig_enabled = c1.checkbox("Enable Instagram", value=bool(cfg["platforms"].get("instagram", True)))
        fb_enabled = c2.checkbox("Enable Facebook Page", value=bool(cfg["platforms"].get("facebook", True)))
        pin_enabled = c3.checkbox("Enable Pinterest", value=bool(cfg["platforms"].get("pinterest", True)))

        st.markdown("### 2. AI Model Selector (अलग-अलग AI Model चुनें)")
        ai_cfg = cfg.get("ai", {})
        provider_keys = list(AI_PROVIDER_PRESETS.keys())
        cur_provider = str(ai_cfg.get("provider", "gemini"))
        provider_idx = provider_keys.index(cur_provider) if cur_provider in provider_keys else 0
        provider = st.selectbox(
            "Default AI Provider",
            options=provider_keys,
            index=provider_idx,
            format_func=lambda k: AI_PROVIDER_PRESETS[k]["label"],
        )
        preset_models = list(AI_PROVIDER_PRESETS[provider]["models"])
        cur_model = str(ai_cfg.get("model", "gemini-helium"))
        if cur_model not in preset_models:
            preset_models.insert(0, cur_model)
        chosen_model = st.selectbox("Select Model Preset", options=preset_models)
        custom_model_override = st.text_input(
            "Custom Model Name (optional override — leave blank to use preset above)",
            value="",
            placeholder="e.g. gemini-4-carbon or gpt-4o-mini",
        )
        custom_base_url = st.text_input(
            "Custom OpenAI-Compatible Base URL (only needed for 'custom' provider)",
            value=str(ai_cfg.get("custom_base_url", "")),
            placeholder="https://api.example.com/v1/chat/completions",
        )
        temperature = st.slider(
            "Creativity (Temperature)",
            min_value=0.0,
            max_value=1.2,
            value=float(ai_cfg.get("temperature", 0.7)),
            step=0.1,
        )

        st.markdown("### 3. Posting Rules & Safety")
        r1, r2 = st.columns(2)
        with r1:
            langs = ["English", "Hindi", "Hinglish"]
            cur_lang = str(cfg.get("language", "English"))
            language = st.selectbox("Default Caption Language", langs, index=langs.index(cur_lang) if cur_lang in langs else 0)
            hashtag_count = st.slider("Default Hashtag Count", 5, 10, max(5, min(10, int(cfg.get("hashtag_count", 7)))))
            timezone_str = st.text_input("Timezone", value=str(cfg.get("timezone", "Asia/Kolkata")))
        with r2:
            dry_run = st.checkbox("Dry-Run Mode (prepare & log only, do NOT post)", value=bool(cfg.get("dry_run", True)))
            max_posts = st.number_input("Max Posts per Day per Platform", 1, 50, int(cfg.get("max_posts_per_day", 5)))
            delay_sec = st.number_input("Delay Between Posts (seconds)", 0, 3600, int(cfg.get("delay_between_posts_seconds", 60)))

        st.markdown("### 4. Image Processing & Pinterest Board")
        i1, i2, i3 = st.columns(3)
        fit_mode = i1.selectbox(
            "Instagram Aspect Ratio Fix",
            ["pad", "crop"],
            index=0 if cfg.get("image", {}).get("instagram_fit_mode", "pad") == "pad" else 1,
        )
        pad_hex = i2.text_input("Pad Background Hex", value=str(cfg.get("image", {}).get("pad_background_hex", "#FFFFFF")))
        default_board_id = i3.text_input(
            "Default Pinterest Board ID",
            value=str(cfg.get("pinterest", {}).get("default_board_id", "")),
        )

        submitted = st.form_submit_button("💾 Save Settings to config.yaml", type="primary")
        if submitted:
            final_model = custom_model_override.strip() or chosen_model
            updated = dict(cfg)
            updated["platforms"] = {
                "instagram": ig_enabled,
                "facebook": fb_enabled,
                "pinterest": pin_enabled,
            }
            updated["language"] = language
            updated["hashtag_count"] = int(hashtag_count)
            updated["timezone"] = timezone_str.strip() or "Asia/Kolkata"
            updated["dry_run"] = dry_run
            updated["max_posts_per_day"] = int(max_posts)
            updated["delay_between_posts_seconds"] = int(delay_sec)
            updated["ai"] = {
                "provider": provider,
                "model": final_model,
                "custom_base_url": custom_base_url.strip(),
                "temperature": float(temperature),
            }
            if provider == "gemini":
                updated["gemini_model"] = final_model
            updated["image"] = {
                **cfg.get("image", {}),
                "instagram_fit_mode": fit_mode,
                "pad_background_hex": pad_hex.strip() or "#FFFFFF",
            }
            updated["pinterest"] = {
                **cfg.get("pinterest", {}),
                "default_board_id": default_board_id.strip(),
            }
            save_config(updated)
            st.success("Saved settings to `config.yaml`!")
            st.rerun()

    st.divider()
    st.markdown("### 5. Environment Secret Status (values are NEVER shown)")
    secret_status = check_secrets_status()
    cols = st.columns(3)
    for idx, (name, is_set) in enumerate(secret_status.items()):
        badge = "✅ Set" if is_set else "⚪ Not set"
        cols[idx % 3].write(f"`{name}`: {badge}")


def main() -> None:
    cfg = load_config()
    _render_header(cfg)
    tabs = st.tabs([
        "🚀 Promotion",
        "🖼️ Image Post",
        "📌 Pinterest Pin",
        "📋 Queue & Logs",
        "⚙️ Settings",
    ])
    with tabs[0]:
        _tab_promotion(cfg)
    with tabs[1]:
        _tab_image_post(cfg)
    with tabs[2]:
        _tab_pinterest(cfg)
    with tabs[3]:
        _tab_queue(cfg)
    with tabs[4]:
        _tab_settings(cfg)


if __name__ == "__main__":
    main()
