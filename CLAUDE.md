# CLAUDE.md — Tèo Dub Studio

## Project
Windows desktop app (Python/Tkinter) + staff web (Flask, teo.pipideal.com via tunnel).
Douyin/TikTok/YouTube/Facebook video → Whisper ASR → Codex translation → Vietnamese TTS dub
(VieNeu/CapCut) → GPU subtitle inpaint → render → Google Drive → scheduled Facebook Page posting
through per-account Chrome automation (Playwright), optionally planned by AI (Codex).

The app is in daily production use by the owner. Treat every change as a change to a live system.

## Where things are
- `teodub/` desktop app + workers. `teodub_web/` Flask web; it only sends commands to the desktop
  (`page_command_bridge.py`), it never drives a browser itself.
- User data lives OUTSIDE the repo: `%LOCALAPPDATA%\TeoDubStudio` (`app.default_data_dir()`).
  Page publishing state: `page-publishing/` (`schedules.sqlite3`, `activity.sqlite3`,
  `accounts.json`, `publish-settings.json`, `browser-profiles/<account>/chrome`, `credentials/`).
- `work/<YYYYMMDD>-<slug>/` per-change evidence: source backups, test logs, `verification.json`,
  before/after data snapshots. Gitignored. Create one for every non-trivial change, and copy every file
  you will modify into `work/<change>/before/` BEFORE the first edit (there is no git to recover from).
- `README.md` — user-facing changelog/guide, **Vietnamese**, newest section on top.
- `HANDOFF.md` — agent-to-agent log, English, newest dated section on top. ~350 KB: read only the
  top 2–3 sections, grep for the rest. Add a new top section after each deployed change.

## Run and test
```
.venv\Scripts\pythonw.exe -X utf8 -B launch.py        # desktop ("Mo Teo Dub Studio.cmd")
launch.py --worker / --campaign-worker / --campaign-batch-worker   # subprocess entry points
tools\start_web.ps1                                     # web ("Mo Teo Web.cmd")
```
Tests are `unittest` (pytest is not installed). Run from the project root with the `.venv` python;
`tests/` is not a package, and `test_web_*` need `.venv-web\Lib\site-packages` on `sys.path`
(Flask) — see `work/20261015-verification-pause/run_final_checks.py` for the working pattern.
Full related suite takes ~6–9 min and launches offline Chrome; prefer focused module lists.
Set `tempfile.tempdir = str(Path(tempfile.gettempdir()).resolve())` in the runner: the shell TEMP is the 8.3
short path (`CHUNGP~1`) and several existing tests fail on it otherwise (not a code defect).
A mirror (copy of the root files + staged code, `work/<change>/mirror`) needs empty `.venv/Scripts/python.exe` and
`pythonw.exe` placeholders, or `app.worker_command` raises and ~10 campaign UI/rotation/controller tests fail.
Other venvs: `.venv-inpaint` (STTN GPU inpaint), `.venv-web` (Flask).

## Module map (flat package, grouped by prefix)
| Area | Modules |
|---|---|
| Dub pipeline | `pipeline` `download` `downloaders/` `asr` `asr_runtime` `codex_translation` `tts` `capcut_tts` `adam_voice` `speech_*` `srt` `subtitles` `subtitle_*` `audio_mix` `render` `inpaint_worker` `wording` |
| Download sources | `downloaders/`: order `douyin_direct` (Douyin's own page, no login/cookies) → savetik → vienphanmem → socialvideo → anysave; `provider_health` remembers paused sources ("Chờ nguồn tải" + campaign auto-resume) |
| Listen-again / caption time (28/10) | `asr._recheck_gaps` re-listens to empty stretches ≥ 4 s with Whisper medium when `asr_model == 'auto'` and the first model was small (filters in `_keep_recovered`; failure keeps the first pass); `render._display_ends` lengthens only the burned caption layer (speaker's end, next line, 6 s cap), never the voice, `final.srt` or the plan |
| Caption cover | `caption_cover` finds the video's own burned-in captions per cue: `_mask` = light strokes darker on BOTH sides within `STROKE_REACH` (not step edges of tables/plates), still for `PAIR_S`, learned caption rows; a line's region keeps only rows on those rows (+ dense runs within `ROW_TOLERANCE` or a whole second line); wide `subtitle_band` band only as fallback |
| Burned caption box | `caption_layout` (owner 22/10): one rectangle per line, square corners, text centred (`\an5\pos`), box always centred horizontally (widens evenly to reach the own caption), vertically max(text, own caption) at the caption rows, `PADDING` 1/6 line, Vietnamese size per video = own caption height (`matched_size`, >= chosen, <= 1.5x); `render._caption_boxes` writes one `captions.ass`; `subtitle_style.SUBTITLE_BOXES` colours; option absent = none |
| Sleep-safe local limits | `common.AwakeTime` (poll gap > `SLEEP_GAP_S` 60 s = sleep): render ffmpeg limit, inpaint stall, voice tempo; `render._work_directory` cleanup never hides the render error; `render.clear_leftover_work` before a re-render |
| Translation line repair | `codex_translation._rejected_ids` + `_repair_lines`: ≤ `REPAIR_LIMIT` unusable lines → one follow-up (`REPAIR_NOTE`); batch record `repair: {ids, metadata}`; review note `REPAIR_REASON`. `_usable_notes`: invalid review notes in a fresh answer are left out (`notes_dropped`), saved results stay strict |
| Translation prompt versions | `codex_translation.PROMPT_INSTRUCTIONS`: never edit a version (jobs pin theirs in `request.json`). v1, v2 (`STYLE_PROMPT_VERSION`) frozen; v3 (23/10) = v2 + `_DUBBING_LENGTH` (~4 syllables/s) and per-cue `seconds` (`_spoken_seconds`: until the next cue, ≤ `SPOKEN_TAIL_MS` after the end) for `TIMED_PROMPT_VERSIONS` |
| Dub timing + ducking | `render` (owner 23/10): a line starts at its picture moment; longer than its room (next line's moment − gap, or the picture end) → `_stretch_clip` (in-process PyAV atempo, ≤ `MAX_FIT_TEMPO` 1.25; 24/10: the line + `STRETCH_PAD_S` .1 s silence, cut to exactly `round(frames/tempo)`, because atempo keeps back up to ~32 ms at the end); behind → `CATCH_UP_GAP_MS` 80; picture keeps the chosen speed, overrun = last frame held (`last_frame_held_s`). Ducking: `_duck_envelope` gain curve (`DUCK_GAIN` .12 under the voice, fades .15/.3 s, `DUCK_HOLD_S` .6) via `amultiply` in BOTH the export and `_expected_audio_mix` (`_original_audio`); only if original_gain > .12, voice_gain > 0 and the source has audio |
| Recognized last line, saved models | owner 24/10: `pipeline._end_with_picture` — ASR/Codex cues from the first one ending > 200 ms past the picture are mapped in proportion onto [that cue's start (an earlier one's if < 1 ms per line), picture end]; one such cue = it just ends with the picture; > `MAX_LATE_LINES` 5 cues starting after the picture, or no room → unchanged (the SRT check stops it); supplied SRTs unchanged; also after wording. `models.saved_first`: VieNeu (`tts.get_model`) and Whisper (`asr.transcribe`) load from the saved Hugging Face cache with `huggingface_hub.constants.HF_HUB_OFFLINE` set for the load; only `LocalEntryNotFoundError`/`OfflineModeIsEnabled` (a file not saved) → the old online load |
| Campaigns (batch) | `campaign*` |
| Campaign link tabs | `campaign_tabs_ui` (owner 23/10): `CampaignArea` = top tab "Chiến dịch hàng loạt" holding a sub-notebook: '＋ Thêm link' = the unchanged `CampaignTab`, then one `CampaignLinkTab` per opened campaign (`campaign-tabs.json`, closing only hides). Link actions go through `CampaignBatchController.run_link` / `stop_link` / `link_state` (no lock probes while polling); per-link stop = `leave-*.json` → row `stopped` (`campaign_batch.LINK_STOPPED`), the other links keep their turns; a link's Chạy = join (rejoins a stopped row). A link's Thử lại video lỗi (owner 24/10) = `retry_link`: `campaign.request_retry` writes `retry-*.json` (the failed numbers), the worker marks those items `retry_once` at the campaign's next run (`requested_retries`, files removed after the manifest save), `should_process` honours the mark, it goes when the video starts (one try), then `run_link`; enabled while links run; the table shows `campaign_tracking.RETRYING`. While the rotation runs, `link_state` also reads the link's last join/leave request the worker has not taken yet (`_waiting_request`): join → 'waiting' (Chạy disabled at once), leave → 'stopped'; the active link stays 'running'. Library "Mở chiến dịch" and Page manager "Tạo nguồn Douyin mới…" select the sub-tabs |
| Bỏ giọng nói gốc (13/11) | `remove_original_voice` (CONFIG_KEYS, `validate_voice_removal`), `voice_removal.py` + `voice_removal_worker.py` (`.venv-inpaint`, Demucs on CPU, pinned model SHA, plain-Python deps only), `Job.background`, `render_video(background=)`, `AudioMixControls` checkbox, `Studio.voice_removal_selection`. `audio_mix_selection` stays two keys. Opt-in; needs `tools/setup_inpaint.ps1`. |
| Chạy video đã chọn (13/11) | `campaign.mark_selected` / `chosen_items` / `absorb_priority` / `picking_order` (`priority` in campaign.json, `first-*.json`), `campaign_selected` (`plan`, `apply`), `CampaignLinkTab.run_selected`. Chosen run first, skip the daily limit; a finished video already sent to a Page is never remade (campaign_posting binds schedules to the current output). |
| Link drop-down (13/11) | `campaign_tabs_ui.CampaignArea` (`mode`, `set_mode`, `sync_list`, `picked`, `list_mode` in campaign-tabs.json). Display only: the notebook stays the source, hidden links keep running/refreshing. |
| Stuck account menu (12/11) | `facebook_page_identity._selector(recover=True)` / `_read_selector` / `_MenuStuck` / `_close_menu` / `_save_picture`: skeleton menu -> Esc + reopen x2 -> one reload -> stop with a picture. Only in a tab without a composer; no click, no Publish. |
| Slow-Facebook waits / stopped before Publish (02/11) | `facebook_web_post` (`OPENER_WAIT_SECONDS`, `_wait_openers`, `PAGE_READY_SECONDS`, `REEL_*`), `facebook_page_identity.SELECTOR_SECONDS`, `page_schedule_recovery.stopped_before_publish` (no submitting/processing event = no Publish click; may be recovered/re-planned). Waiting only: no new click, no retry of Publish. |
| Post anyway (30/11) | `facebook_page_identity._open_home` (`ACTOR_CHECK_TRIES` 3 × `ACTOR_CHECK_SECONDS` 45 in `verify_page_actor`), `BrowserPagePublisher._attempt_unsent` + `_close_finished_tabs`, `PageScheduleController.fail(stopped=)` / `unsent_retries` / `_retry_unsent`, `page_schedule_recovery.recover(automatic=)` / `auto_retries` / `AUTO_RETRY_LIMIT`. Tests `test_page_post_anyway`. |
| Full-page composer /post/create (09/12) | `facebook_web_post`: `PAGE_COMPOSER_PATH`, `_page_composer`, `_safe_page` (tab sent there from the verified Page: `_teodub_composer_page`), `_observe(later=)`, COMPOSER_SCRIPT `media`/`page_stage`, `_observe_page_composer`, `_page_composer_steps`, `_local_video` (PyAV length/size vs Facebook's printed length), layout `page_composer` + `media_length`. One video only; Facebook schedule and text/image posts stop before typing. 10/12: Vietnamese Facebook lines too ("Đang kiểm tra nội dung có bản quyền", "Thước phim của bạn an toàn để đăng!"; F2 PC). Tests `test_page_full_composer` |
| Hẹn giờ đăng trên Facebook (26/11, 08/12) | `page_schedule_facebook` (blocks, scheduler, `facebook-schedule.json`, labels), `page_schedule_facebook_ui`, `facebook_web_post._choose_schedule` / `_schedule_taken`, `facebook_schedule_check` (08/12: reads Facebook's Scheduled list, read only; a row's `check` = seen/doubt/missing/unread; "Đã hẹn" only when seen). A missing post is scheduled again once: `_to_resend` / `_third_look` / `_send_again`, `read_published`, `send_missing_again`, row fields `resend` (look/sent/no), `resent_to`. Tests `test_facebook_schedule*`. |
| Look after every post (08/12) | `page_post_look` (`post-checks.json`: what came of each post's look; labels), run by `page_schedule_facebook.FacebookScheduler` (`look_now`, `_checks`, `_posts_looked_for`, check value `lost`, `resend_lost`), read by `facebook_schedule_check.check(posted=)` / `read_published`, windows `page_schedule_facebook_ui.alert`. Read only; "đã thấy trên Page" is not a receipt, an absent or lost post is only reported. Tests `test_post_look`. |
| Bulk re-plan of past appointments (30/10) | `page_schedule_replan.py` (+ `_ui`) and the button in `page_schedule_ui`: select many video rows -> new future times from the Page's daily times -> reschedule/recover -> `start_many`. Possibly-sent rows (submitted, publish/verify phase) are skipped, never moved. |
| Open a link's channel (31/10) | Button "Mở kênh" on a link's tab (`campaign_tabs_ui.CampaignArea.open_channel`): runs `channel_login.open_chrome_login` on a thread in Tèo's own Chrome profile (`douyin-channel-browser/chrome`); look only, one window at a time, does not set `login_pending` so runs continue; holds the profile lock, so scans on that profile wait; `restart.busy_reasons` waits for it. |
| Add new channel videos to a link (30/10) | `campaign_append.py` (+ `_ui`): button "Lấy thêm video mới…" on a link's tab re-reads the link's `discovery.channel`, keeps only videos no saved campaign has (`known_urls`/`split_known`), appends them after the last video (`append_videos`, campaign.json written last, old items untouched). While a rotation runs only a request (`append-*.json` in the queue folder) is left and `campaign_batch._absorb_appends` applies it between turns and renews the row's `config_identity` (the identity guard stays strict). Never write campaign.json from the desktop while its worker runs. |
| Sample captions per Page (30/10) | `page_ai.style_samples` (optional key, `MAX_STYLE_SAMPLES`, `_check_style`, `STYLE_SAMPLES_RULE`) + the card in `page_ai_ui`: pasted captions of another Page, sent to the AI only as a voice model; absent key = old behaviour. |
| `/people/<name>/<id>/` Page address (30/10) | `facebook_web_post._target_url` / `_page_id` / `_safe_page` (+`_where`), `facebook_page_identity._matching_url`, `facebook_accounts.save_page_link`, `facebook_page_discovery`: Facebook's address for a Page without a username; the numeric ID must still equal the saved Page ID. |
| Video limit 10.000 (29/10) | `channel_discovery.MAX_SCAN_VIDEOS` + `scan_timeout` (0.6 s/video, min 180 s; login wait stays 180 s), `campaign.MAX_CAMPAIGN_VIDEOS` (+ `progress` while saving), `campaign_ui.display_big_table` for campaigns > `BIG_TABLE_ITEMS` (1.000): rows read in slices (`BIG_TABLE_SECONDS`, `BIG_TABLE_REFRESH_S`), table written only where it differs; ≤ 1.000 items = the old path. `campaign_batch.MAX_CAMPAIGNS` and the autopilot limit unchanged. |
| Caption size / word times (29/10) | `caption_layout.matched_size` = `min(max(MIN_SUBTITLE_SIZE, round(own letters)), 1.5 x chosen, MAX)` (may be below the chosen size; no own captions = chosen); `asr._spoken_pieces`: first-pass `word_timestamps=True`, a line = first to last spoken word, split where two words are > `WORD_SPLIT_GAP_S` (2 s) apart, no word times = the segment as before |
| Source wait in turns (28/10) | `campaign_batch._run_rotation`: a campaign that pauses with `campaign.WAITING_SOURCE` + `resume_after` (`_source_wait`) rests alone — row `pending` + `wait_until = max(resume_after, now+SOURCE_WAIT_MIN)`, `_next_turn` skips it, the other links go on; all remaining links waiting → earliest row `paused`, queue paused (desktop auto-resume as before); a fresh pass with nothing selectable only because of waits clears them (Chạy/Tiếp tục = try now); own Chạy pops `wait_until`. Douyin `filter_reason == status_deleted` → reason `video_gone` → `browser_download._gone_ending` = red failure of that video (message must not start with `WAITING_SOURCE` nor hold pause keywords), never a wait |
| Campaigns in turns | owner 23/10: queue `order: rotate` (`campaign_batch.ROTATE`, `next_index`, `_run_rotation`): one video per campaign per turn via `campaign._run_campaign_locked(max_videos=1, verify_done=first turn only)` → result `turn_over`, manifest paused + `ROTATION_WAIT`; joins while running = `join-*.json` (`add_to_rotation`, worker is the only queue writer). A campaign running on its own hands over between videos when `ROTATION_REQUEST` exists (ignored under a supervisor); `CampaignBatchController.join` / `complete_handoff` (queue `handoff_from`, starts once that campaign's video is done). Serial queues have no `order` key and are unchanged |
| Voice/content learning | `voice_learning*` `voice_profiles` `video_content*` `learning_download` |
| Drive | `google_drive*` `drive_*` |
| Facebook accounts/browser | `facebook_*` `desktop_browser` `channel_*` |
| Input notices (28/10) | `page_ai_ui.PageAIPanel.clock_text` (9:30 → 09:30 before `page_ai._check_slots`), `save_notice` prefixed to the panel status by `refresh()`; `campaign_ui.discover_notice` on the red `notice` line, re-applied by `display()`. Refusals of an owner's input must stay visible: a periodic refresh must not overwrite them |
| Page publishing | `page_schedule*` (store, recovery, removal, new attempt), `facebook_web_post` (publisher), `page_browser_reconcile`, `page_publish_settings`, `page_activity`, `page_status`. The actor switch is `facebook_page_identity.ensure_page_actor` through the account menu (`PROFILE_NAMES`; 24/10: the button reads "Account, your profile", its dialog "Your profile", then "See all profiles" → "Select profile", ", currently selected"); without it a plain-text composer author is never accepted. 26/10: reads around the switch survive Facebook's reload (`_steady`, `performance.timeOrigin`, `SWITCH_RELOAD_SECONDS`), `_can_switch` gives each tab `TAB_CHECK_SECONDS` via `open_editor` (crashed skipped, no answer refuses), the publisher closes only its own finished attempt tabs at the next prepare (`_post_tabs`, `_close_finished_tabs`, `FINISHED_TAB_SECONDS`), and `facebook_ui` shows `STALLED_MESSAGE` when a started request outlived the watchdog |
| AI planning | `page_ai*` `page_content_*` `codex_chat` |
| Channel autopilot | `channel_autopilot*` — Douyin channel → campaigns → Page AI sources (review mode only); see `SPEC-channel-autopilot.md` |
| Fixed posting times | `page_ai.fixed_slots` + panel fields: owner picks first time/gap, AI writes captions only (validated) |
| Auto mode from campaigns | `page_ai.auto_slots` + `PageAIController.auto_tick`; policy key `auto_campaign` (owner opt-in per Page: caption + auto-approve + auto-post). 09/12: `fit_videos` cuts the request to the videos that fit `MAX_CONTEXT`; `observe` keeps the videos the AI was not given waiting, so turns follow until none is left. 09/12: `usable_plan` keeps the right posts of a wrong answer, Tèo fills in `plan_id`, `AISlip` = no usable post, asked again up to `AUTO_SLIP_LIMIT`. Tests `test_page_ai_turns`, `test_page_ai_slips` |
| Per-video posting times (28/10) | optional `slot_times` (panel checkbox "Đặt giờ riêng cho từng video"), mutually exclusive with `slot_start`/`slot_gap`; `fixed_slots`/`_owner_times` use the list directly, `auto_slots` dispatches to `_auto_slots_custom`: a time already passed today is owed and filled `AUTO_LEAD_SECONDS` after the video is ready (whole seconds — `math.ceil`, never a sub-second stamp, or the `isoformat(timespec='seconds')` round-trip in `context`/`validate_plan` refuses the plan), owed times spaced `AUTO_DEBT_GAP_SECONDS` (900s) apart |
| Bỏ nguồn hides schedules (11/12) | `page_ai_source_removal` (`removed_campaigns` diff only, `plan`, `pull_plan`, `apply`, `movable`) + `page_ai_ui.ask_source_removal` / `build_source_removal_dialog` / `apply_source_removal` in `save`: a source removed in this edit → Có / Không / Hủy; "Có" = `controller.remove_many` ("Xóa video", video released) on never-sent rows (`_untouched`), then optional pull-forward with `page_schedule_replan` rules (same plan as shown or nothing). Re-adding the source: AI re-plans (new captions). Tests `test_page_ai_source_removal` |
| Web số liệu (14/12) | `stats_share` (daemon thread `start_in_background`, started in `app.py` inside try/except; off until a `TEO1.` code is saved; reads page-insights/accounts/schedules read-only like the Page table; writes only `<data>/stats-share/` (settings, DPAPI-sealed key, status); POST `/api/may-gui`, 15 s per network step, no redirects; changed numbers at most every 15 min, else hourly; refusals back off) + `stats_share_ui` ("Web số liệu…" button after "Quản lý Page / Bài viết" in `facebook_ui`). Web side: Cloudflare Worker + D1 at https://teo-so-lieu.pipideal.workers.dev, code in `work/20261212-page-stats-all-machines/web`. Tests `test_stats_share`, `test_stats_share_ui` |
| Page AI panel flags | `page_ai_ui.HIDE_AI_SCHEDULE_CONTROLS` (19/10) and `HIDE_STRATEGY_LINK` (23/10, strategy chat row under the goal) hide owner-unused controls; code, stored values and the Kế hoạch tab link stay |
| Video caption style | `page_ai.CAPTION_STYLE` (owner 23/10: 8–20 words, hook first, natural voice, no engagement bait, goals win) in `make_prompt`; `_dialogue_samples` spreads each video's dialogue over start/middle/end (`DIALOGUE_*`) |
| Reel caption editor | `facebook_web_post._caption_editor`: same visibility as `COMPOSER_SCRIPT` (ignores aria-hidden/inert layers) so the filled editor is the verified one; stops list candidates via `EDITOR_DETAIL` |
| Caption review | `plan_review_ui` + review API in `page_content_plan` (`reviews` table, revision plans) |
| Meta Graph API (stalled) | `meta_page_api` |
| Runtime | `app` `restart` `page_command_bridge` `web_*` `common` `models` `ai_models` |

`*_ui.py` (plus `adam_voice`, `dialogue_editor`) are Tk. Non-UI modules must not import Tk or UI modules.

## Ubiquitous Language
| Term (code) | UI (Vietnamese) | Meaning |
|---|---|---|
| Account | Tài khoản | One Facebook login = one isolated Chrome profile. One input slot at a time. |
| Page / Page ID | Page | Always identified by the **numeric** Page ID, never by name or link. |
| Schedule | Lịch | One video/text bound to one Page at a due time. Armed (`Bật`) or saved-unarmed. |
| Post | Bài / bản nháp | Frozen body + media (SHA-256) a schedule publishes. |
| Attempt | Lượt | One prepare→upload→Publish run. Has append-only events. |
| Receipt | Bằng chứng | Evidence that a submission is really published (owner, full caption, video). |
| Submitted, unverified | Đã gửi — chưa xác minh | Publish clicked once; publication NOT confirmed. |
| needs_attention / unknown | Cần kiểm tra | Outcome unclear. Human checks Facebook. Never auto-resolved. |
| Safe restart / transfer | Khởi động lại, giữ công việc | The only way to load new code into the running desktop. |
| Campaign / Source | Chiến dịch / Nguồn | Batch of source videos producing finished (dubbed) videos. |
| AI policy / Plan | Đăng theo kế hoạch AI / Kế hoạch | Per-Page AI config; `teo-page-plan` block from Codex. |
| Channel source | Nguồn kênh | Douyin channel + target Pages + frozen dub settings; feeds Page AI, never arms or posts. |
| Seen video | Video đã lấy | Channel video already claimed into a campaign; never fetched again (global). |
| Review / revision plan | Duyệt caption | Per-item edit/decision on an immutable proposal; approval creates a revision plan with only the chosen items. |

## Safety invariants — the one-way doors (never break, never "simplify" away)
1. **One Publish click per attempt.** Never upload or click Publish again for an attempt that was
   submitted or whose result is unknown. No automatic retry, replay, or catch-up of missed
   schedules after restart. Re-posting only through the explicit user-confirmed flows
   (recovery / recreate / new attempt), which keep the old attempt and evidence intact.
   Owner-approved exception (30/11/2026): a schedule whose Chrome step stopped with an error BEFORE any Publish click
   (`page_schedule_recovery._eligible`, no submitting/processing/published event) gets Tèo's own new attempt
   (`PageScheduleController._retry_unsent`, +`AUTO_RETRY_SECONDS` 900, at most `AUTO_RETRY_LIMIT` 3, `schedule_auto_retries`).
   Owner 08/12/2026: also a "Hẹn giờ đăng trên Facebook" send that stopped BEFORE its "Lên lịch" click; Tèo posts it itself at
   its own time (`facebook_unsent`). Never for a clicked/unknown-after-click attempt or a hand pause.
   Owner 08/12/2026, the only exception after a click: a "Hẹn giờ đăng trên Facebook" post that Facebook does not have after
   three looks (Scheduled list ×3, the last one also the published list, proven read) gets ONE fresh attempt at the same time
   (`page_schedule_new_attempt.resend`, `schedule_resends`). Not sure → only reported.
2. **Never claim "published" without a receipt**: numeric Page owner + full caption + matching
   video (duration/aspect), associated with that submission. Not from a button click, a closed
   form, a toast, or a Reel URL inferred from `content_id`. Ambiguity fails closed → unverified.
3. **Persisted history is append-only.** Old events, attempts, receipts and source reservations are
   never rewritten or deleted. Schedule/post changes commit in one SQLite transaction
   (DELETE journal, not WAL), lock order schedule → post, re-validate before commit.
4. **Deploy only via the built-in safe restart.** Never kill the desktop or Chrome. If restart is
   blocked by an open Facebook composer, leave the composer alone and tell the user.
   (Owner 26/10: the publisher may close tabs it opened itself for a finished attempt; never a tab
   showing an editor, one that does not answer, or one Tèo did not open. Owner 30/11: except its own tab whose
   attempt is over and never clicked Publish (`_attempt_unsent`), even with the composer open.)
5. **No live side effects without explicit user approval in this session**: no real Facebook
   action, AI (Codex) call, Meta API call, schedule arming, or user-data edit. Tests use temp stores
   and offline Playwright fixtures; never point a test at the production data path.
6. **Before/after preservation check** around any deploy: settings, schedule/post/event tables and
   campaign file hashes unchanged (pattern: `work/*/audit_data.py`, `before-data.json`).
7. **No secrets handling**: never read cookies, passwords or SMS codes; never copy Chrome profiles;
   Page tokens stay DPAPI-encrypted under `credentials/`.
8. **AI calls**: Codex CLI on the user's ChatGPT login (no paid API). No automatic model fallback or
   retry; at most one AI run per Page per day. One owner-approved exception (22/10): when at most
   `codex_translation.REPAIR_LIMIT` (3) lines of a translation batch come back empty/too long/Chinese,
   one follow-up request for only those lines; still unusable → stop as before. Second owner-approved
   exception (09/12): a Page AI auto turn without a single usable post (`page_ai.AISlip`) is asked again
   after about 5 minutes, at most `AUTO_SLIP_LIMIT` (3) such turns in a row, then the auto mode stops;
   quota, timeout and other errors stop at once. Whisper: no silent GPU→CPU fallback mid-job.

## Reporting rules
- Say "offline-tested" vs "live-verified" explicitly. Offline success never proves a real post.
- Overlapping test runs are not summed. Report the exact command/module list and pass count.
- Facebook automation can get accounts restricted (Meta ToS). Never promise a safe posting rate.

## Boundaries (shipright) — for new and touched code
1. UI (`*_ui.py`) → controller/store; stores never import UI. Web → desktop only via the bridge.
2. `facebook_web_post.py` is the adapter for Facebook's DOM: raw DOM/text stays inside it; the rest
   of the app sees typed outcomes (submitted / receipt / needs_attention).
3. One owner per SQLite store; other modules go through its functions (see debt below).
4. Every external call (Facebook, Codex CLI, Meta, downloads, Drive) has a deadline and a defined
   result on timeout — usually "stop and mark for checking", never "try again".

## Tech debt log
| Debt | Trigger to fix |
|---|---|
| No git repo — rollback relies on `work/` backups | Now: `git init` + baseline commit (user approval pending) |
| `facebook_web_post.py` ~2,440 lines, most fixes land here as Facebook's UI changes (26/10 fix stayed in scope, trigger still open) | Next publisher fix: extract DOM readers/result parsing behind the adapter, test via fixtures |
| `page_browser_reconcile`, `page_schedule_recovery`, `page_schedule_new_attempt` open the schedule DB directly | When a 4th module needs it: move into one schedule-store API |
| `schedules.finished_at` means both "published" and "sent once, unverified" (`submitted`); guards that read it alone misfire (16/10 new-attempt bug) | Next guard touching `finished_at`: read the state/removal record, not the timestamp |
| Meta Graph API path stalled at Meta phone verification | User finishes verification → prefer API over browser for posting |
| README/HANDOFF too large to load | Keep CLAUDE.md as the entry point; archive HANDOFF sections older than 14 days |
| `test_douyin_direct…test_a_short_share_link_is_followed_to_the_video_page` leaks to the real network (Chrome follows a route-fulfilled 302 navigation outside `context.route`; real Douyin answered with its WAF bot-check page on 10/12); put in `scripts/known_failures.txt` for 1.0.21 (owner "cách 1") | Next: keep the redirect offline in the test (no fulfilled 3xx on a navigation), then remove the line |
| `campaign_batch._requests` orders join/leave files by `(st_mtime_ns, name)`: two written in the same clock tick tie and `join-` sorts before `leave-`, so an earlier stop wins over a later run; `test_the_later_of_stop_and_run_wins` fails ~50% (found 24/10; harmless by hand) | Next `campaign_batch` change: give each request a sequence number and order by it |

## Ask before doing
- **Never edit `teodub/` while a job or campaign runs** (check the campaign status / `execution/worker.lock`).
  Workers import modules lazily from disk, so one process can mix old and new code: on 21/10 an edit made
  video 7 fail mid-render (`cannot import name 'SUBTITLE_BOXES'`). Ask the owner to press Dừng first, or wait.
- Anything touching invariants 1–8, the publisher's submit path, or the safe restart flow.
- Adding a dependency to any venv; changing a persisted state key or status API field.
- Deleting or rewriting anything under the data root or `work/`.

## Shipright state
Level: L3 (production, operating) — HARDEN for Page publishing
Active: INSTALLED on this PC 14/12 16:50 (Tèo closed by the owner; not released; the owner committed it 15/12 10:44 as babac47 "trang số liệu" and pushed to origin/main, and another PC (accounts F17, F2) had the "Web số liệu…" button at 14:43 15/12, likely after a git pull): "Web số liệu" Tèo side (stats_share + stats_share_ui, 5 lines in app.py, a button in facebook_ui.py; work/20261212-page-stats-all-machines: live run 523 tests OK, user data 39/39 unchanged); its web page went live the same day at https://teo-so-lieu.pipideal.workers.dev. Before that INSTALLED on this PC 11/12 10:51 (Tèo closed; not released; the owner committed it 12/12 09:20 as 591ea71, whose message "thêm phần tìm kiếm theo nhân viên…" does not match its content, and pushed): "Bỏ nguồn" hides that source's never-sent schedules on the Page + optional pull-forward (work/20261211-source-removal-schedules, 25 new + 1006 related tests OK, dry run on a data copy OK). Before that RELEASED 1.0.21 on 10/12 10:46 (commits 9bdb5fc + e2ef1d3 + a2144a3 + 8ad5cb0, release tool 3,739 tests, zip SHA aad345c6…): Vietnamese lines on the full-page composer ("Đang kiểm tra nội dung có bản quyền", "Thước phim của bạn an toàn để đăng!") for the F2 PC; installed on this PC 09:48 with Tèo closed. Before that RELEASED 1.0.20 on 09/12 16:30 (commits 9ffb60d + cb7cd53, full suite 3,736 tests): 09/12 posting on Facebook's full-page composer /post/create, Page AI in turns and one wrong post left out, 08/12 "Hẹn giờ Facebook" check, automatic re-schedule of a missing post, a look after every post, 03/12 campaigns-on-D posting fix. Before that: RELEASED 1.0.19 on 30/11 ~11:00 (commit 711af72 + d4208ca, release tool ran 3,549 tests, SHA verified on GitHub): 26/11 menu recovery, slow Page open, "post anyway" (30/11), and "Hẹn giờ đăng trên Facebook" (off unless a Page is turned on; its fixes 1–4 still await the owner's approval). This PC: post anyway installed 10:20 with Tèo closed, loads when Tèo opens
Next: "Web số liệu" (Page numbers of every PC on one Cloudflare free-plan page, own password; work/20261212-page-stats-all-machines): the page is LIVE since 14/12 at https://teo-so-lieu.pipideal.workers.dev (owner's "cách A": pipideal.com's DNS is back on Namecheap since ~10/11, so no custom domain; live-verified 18/18 + 19/19 checks; the owner made the owner account; SETUP_CODE deleted; wrangler logged out). Tèo side INSTALLED on this PC 14/12 16:50; the owner connected it as "F1" and the first real send is live-verified (15/12 09:32:14: status 200, 16 rows = 15 Page IDs, rebuilt snapshot digest = sent digest; findings.md "First real send 15/12"); PCs that run `git pull` get it from origin/main (pushed 15/12 10:44; each PC needs its own code: page → Máy → Thêm máy); PCs that update with "Cập nhật phiên bản" need release 1.0.22 (only on the owner's word). Then: owner on du lịch toàn cầu: Thêm nguồn video-trái-cây → Lưu → Bỏ nguồn → Lưu → "Có, ẩn lịch" (64 rows hidden, 62 moved up); release 1.0.22 only when the owner asks. F2 PC presses "Cập nhật phiên bản" (1.0.21) while no post is preparing, then "Khởi động lại, giữ công việc" — owner used `git pull` there before the push (got nothing); watch F2's first post after it. Owner checks Facebook's notices for the 4–7 Sài Thật posts Facebook dropped (work/20261210-f2-post-errors/findings.md) and decides which to post again; fix the Douyin short-link test to stay offline and remove it from scripts/known_failures.txt; third PC press "Cập nhật phiên bản" while idle; F2: owner recreates Video 53 (Vợ Chồng A Lý) and Video 911 (Sài Thật Nói Thật, 29/11 19:00) with "Bỏ lượt cũ và tạo lịch mới…"; "Hẹn giờ đăng trên Facebook" fixes 1–4 await approval; Vợ Chồng A Lý numbers never read ("Chưa thấy số liệu sau 30 giây", since 27/11) — not investigated; Thế giới động vật owed-slot wording/rule (16:45) awaits the owner's choice; "Thích ăn ngon"/"Mẹ Thiên Nhiên" duplicate Page-name header
Last shipped: 14/12 Web số liệu page (web only, Tèo unchanged) -> signal: after DUYỆT CÀI, each machine whose code is pasted shows its Pages on the page with the same numbers as that machine's Quản lý Page, and Tèo's "Web số liệu…" window shows no error; check by 21/12 (this PC "F1": yes, 15/12 09:32; staff PCs wait for 1.0.22). 11/12 Bỏ nguồn hides schedules -> signal: the owner's first real "Có, ẩn lịch" hides exactly the never-sent rows of that source (Hiện video đã xóa shows them), the other posts move up and post at their new times, and no sent video of that source is scheduled again after the source is re-added; check by 14/12. 10/12 1.0.21 Vietnamese full-page composer -> signal: on F2 (account F2) a "Đăng ngay" or timed post reaches "Đã bấm Đăng một lần" and is on the Page once with its caption; another "Video chưa sẵn sàng sau 15 phút" with Facebook showing a different Vietnamese line = capture it; check by 12/12. 09/12 full-page composer -> signal: on tài khoản cá nhân a video post reaches "Đã bấm Đăng một lần" and is on the Page once with its caption; a stop "Video chưa sẵn sàng sau 15 phút" or "Facebook ghi video dài …" every time = the reader does not fit; check by 11/12 (first live post 09/12 15:53, Video 5: one Post click, the look after it saw 1/1 on the Page). 09/12 one wrong post left out -> signal: journal "Bỏ bài AI nhầm" with the other posts armed, and no auto mode switched off by a single slip; check by 16/12. 09/12 Page AI in turns -> signal: du lịch toàn cầu's "Chưa xếp lịch" goes 123 -> 0 in about 5 turns and no run says "vượt giới hạn"; check by 10/12 (this PC's ai-planning runs read 10/12: 93 -> 63 -> 40 -> 9 -> 0 between 09:25 and 10:38 on 09/12; the two "vượt giới hạn" runs were 08:37/08:42, before the 09:06 install; one slip at 09:35, before the 10:20 fix; that Page's auto mode is off since a save at 17:27 09/12 — awaiting the owner's confirmation). 08/12 look after every post -> signal: chrome-log.txt "Kiểm tra sau khi đăng: … thấy N/N bài vừa đăng trên Page" after every post; a post it calls absent is really not on the Page; "chưa xem được" every time = the published-list reader does not fit; check by 15/12 (live-verified 08/12 17:11–17:50: 8 lost posts of 03–07/12 found, all real). 08/12 automatic re-schedule -> signal: chrome-log.txt "tự hẹn lại N bài thiếu", then Facebook has exactly one such post; "chưa chắc bài thiếu đã đăng hay chưa" every time = the published-list reader does not fit the real page; check by 15/12. 08/12 Facebook schedule check -> signal: chrome-log.txt "Facebook có N/N bài vừa kiểm tra" after every block, and a post it calls missing is really absent on Facebook; "chưa kiểm tra được" every time = the list reader does not fit the real page; check by 15/12. 30/11 post anyway -> signal: rows read "Tèo tự đăng lại lúc … (lần n/3)" and then post; no row ends "Tài khoản đang có hộp soạn bài chưa đóng" because of Tèo's own leftover composer; a "đã tự đăng lại 3 lần" or a retry ending "Hộp bài viết có nội dung/tệp từ trước" = look again; check by 07/12 (F2 only after the release). 26/11 menu recovery and slow Page open -> check by 03/12. Older pending: 1.0.18 Shopee button, 1.0.16 numbers after post, 1.0.8 Page ID, "Lấy thêm video mới…" (30/10)
Last updated: 2026-12-15
Skills active: none installed; bundled: /security-review, /code-review (user-run), /run
Registry: desktop app + browser automation + AI (Codex CLI)
