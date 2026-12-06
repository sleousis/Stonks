# Stonks notifications and alerts: requirements (NOTIF)

Date: 2026-12-06. Baseline: branch feat/roadmap at b1e2d520, rechecked by the completeness critic at 6edd55c6 (line numbers spot-checked and still match). Read only pass: no tests or servers were run, so "existing" rests on code and test names read on those commits.

Critic pass (2026-12-06): rows marked "(critic)" in the Evidence column were added or changed in the completeness review. Status changes are listed under "Critic changes" near the end.

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-NOTIF-<SUB>-<n>`. Numbers are stable. New items go at the end of a sub-area.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (code does it today, evidence cited), partial (what is missing is said), new (not built).
- Every requirement is one testable sentence.
- Paths are relative to `src/stonks/` unless they start with `web/`, `tests/`, `docs/` or `config/`. `file:n` or `file:n-m` are line numbers on the baseline.
- Sources: code paths, docs, principle numbers (P12 and so on), and URLs for researched practice (listed again under Research sources).
- Cross-cutting bar for every item: never crash, never stall, point in time, vendor-agnostic schemas, phone first, roles viewer, trader, admin, and a clear PAPER or LIVE label on anything about a book.

Scope map: producers (tick, halts, price alerts, screen alerts, calendar event alerts, briefings, broker health) publish an `Event` to `NotificationRouter` (`notify/router.py`), which writes the in-app feed row, an outbox row and one delivery row per channel target in the producer's transaction. `DeliveryWorker` (`notify/worker.py`) sends to channels from the `@register_channel` registry: `webpush`, `email`, `webhook`, `telegram`, `log`. The Telegram bot (`telegram/`) also answers commands. Console: `web/src/app/pages/notifications/`, `web/src/app/shared/ui/notification-prefs.ts`.

## 1. Event model and routing (ROUTE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-ROUTE-1 | Every notification is an `Event` with a category from the closed set signal, order, fill, risk, system, briefing, price_alert, event_alert, screen_alert, and an unknown category is refused at construction. | must | existing | `src/stonks/notify/events.py` (`Category`), `src/stonks/store/migrations_sqlite/073_notify_decisions.sql`; `tests/unit/test_notify_events.py::test_unknown_category_rejected` |
| REQ-NOTIF-ROUTE-2 | Urgency defaults to high for the risk category or the error level and to normal otherwise, unless the producer sets it. | must | existing | `notify/events.py:376-378`; `test_notify_events.py::test_urgency_defaults_follow_category_and_level` |
| REQ-NOTIF-ROUTE-3 | Title and body are flattened to one line without control characters and capped at 80 and 240 characters. | must | existing | `notify/events.py:263-264`, `:285-290`; `test_notify_events.py::test_text_is_single_line_and_capped` |
| REQ-NOTIF-ROUTE-4 | A deep link is accepted only as an app-relative path, so no notification can carry an absolute or protocol-relative URL. | must | existing | `notify/events.py:293-301`; `test_notify_events.py::test_deep_link_must_be_app_relative` |
| REQ-NOTIF-ROUTE-5 | The router resolves an audience (users, portfolio owner, admins, strategy subscribers by mode) to active human users only, sorted and without repeats. | must | existing | `notify/router.py:107-134`; `tests/integration/notify/test_router.py::test_owner_audience_reaches_only_the_portfolio_owner`, `::test_disabled_and_service_users_are_skipped`, `::test_subscribers_audience_uses_enabled_notify_subscriptions` |
| REQ-NOTIF-ROUTE-6 | A dedupe key reaches each user at most once (forever by default, or once per configured window), enforced by a unique index across processes. | must | existing | `notify/router.py:141-182`, `notify/settings.py:30`; `test_router.py::test_dedupe_key_blocks_a_repeat_forever_by_default`, `::test_dedupe_window_rearms_the_key` |
| REQ-NOTIF-ROUTE-7 | Publishing joins the producer's transaction, so an event and its notification rows commit or roll back together. | must | existing | `notify/router.py:95-103`; `test_router.py::test_publish_joins_the_callers_transaction` |
| REQ-NOTIF-ROUTE-8 | Configured secrets, credential query parameters and bearer tokens are redacted from title and body before anything is stored. | must | existing | `notify/router.py:89-91`; `test_router.py::test_secrets_are_redacted_before_anything_is_stored` |
| REQ-NOTIF-ROUTE-9 | A high urgency event for a user with no working push device also goes to the fallback channels (webhook, email, Telegram) unless the user explicitly turned that channel off for the category. | must | existing | `notify/router.py:213-222`; `test_router.py::test_high_urgency_falls_back_when_no_push_device`, `::test_explicit_opt_out_beats_the_fallback` |
| REQ-NOTIF-ROUTE-10 | A new channel is one new module registered with `@register_channel`, with no central list edited. | must | existing | `notify/channels.py:118-128` (`register_channel`); `test_notify_events.py::test_register_channel_rejects_duplicates`. Source: CLAUDE.md registries rule, P43 |
| REQ-NOTIF-ROUTE-11 | Every event about a portfolio carries that portfolio's id and its mode (paper or live), and every channel shows "PAPER" or "LIVE" as the first word of the title. | must | partial | Signals on trial say "no real money" (`notify/router.py:268-269`, `test_router.py::test_notify_signal_labels_strategies_on_trial`). Order, risk and halt events carry `portfolio_id` but no mode and no label (`production/tick.py:2085-2117`, `production/halts.py:470-500`). Source: cross-cutting paper vs live rule, PRODUCT.md line 15 |
| REQ-NOTIF-ROUTE-12 | Events of one burst for one user and category (more than 5 within 10 minutes) collapse into one summary delivery per channel, while each event keeps its own feed row. | should | new | Today only quiet hours produce a digest (`notify/worker.py:129-141`). Source: alert fatigue research (repeated alerts drive overrides) https://pmc.ncbi.nlm.nih.gov/articles/PMC5387195/, MDN "assistive, not disruptive" https://developer.mozilla.org/docs/Web/API/Push_API/Best_Practices |
| REQ-NOTIF-ROUTE-13 | Each category has a documented default urgency and default channels in one table (`docs/`), generated from code so the doc never drifts. | should | new | Defaults are spread over `notify/events.py:270-278`, `channels.py` and each producer. Source: P44 one source of truth |
| REQ-NOTIF-ROUTE-14 | Briefings have their own category, so a person can route or mute them apart from system alerts. | should | existing | `briefing` category (`src/stonks/notify/events.py`, migration `src/stonks/store/migrations_sqlite/073_notify_decisions.sql`, which copies a person's system switches to it); `src/stonks/app/briefings.py` publishes as `briefing`; console row in `web/src/app/shared/ui/notification-prefs.ts`; `tests/integration/app/test_briefings.py`. Source: NN/g https://www.nngroup.com/articles/push-notification/; Owner NOTIF5 (2026-12-06) |
| REQ-NOTIF-ROUTE-15 | A dedupe key for an event that can happen more than once a day (orders rejected, orders waiting for approval) names the batch (tick id or ticket ids), so a second batch on the same day still notifies. | must | partial | (critic) Keys are per portfolio per day: `rejected:{portfolio_id}:{as_of}` (`production/tick.py:1810`) and `tickets:{portfolio_id}:{as_of}` (`production/tick.py:2135`), so a second rejection or approval batch the same day (intraday engine, re-run tick) is silently dropped by REQ-NOTIF-ROUTE-6. Halt, signal, price and screen keys are already per instance. |
| REQ-NOTIF-ROUTE-16 | Every producer is listed in one generated table with its category, level, urgency, audience and dedupe key pattern, and a test fails when a producer publishes outside that table. | should | new | (critic) Producers are spread over at least 12 modules (REQ-NOTIF-TRADE-5). Extends REQ-NOTIF-ROUTE-13 to audience and dedupe, which is where ROUTE-15 hid. |

## 2. Delivery and reliability (DELIV)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-DELIV-1 | Delivery runs outside any producer transaction, so a push, mail or Telegram outage never blocks or fails a tick. | must | existing | `notify/worker.py:1-3`; `docs/design/accounts-and-modes.md` section 7 (outbox) |
| REQ-NOTIF-DELIV-2 | Two workers never claim the same delivery row, and a row whose lease ran out mid-batch is never sent twice by the first worker. | must | existing | `notify/worker.py:146-179`; `tests/integration/notify/test_worker.py::test_claim_is_exclusive`, `::test_a_row_whose_lease_ran_out_mid_batch_is_never_sent_twice` |
| REQ-NOTIF-DELIV-3 | A row left in `sending` by a crashed worker is claimed again after its lease (120 s default). | must | existing | `notify/worker.py:152`, `notify/settings.py:35`; `test_worker.py::test_stale_claim_is_recovered_after_the_lease` |
| REQ-NOTIF-DELIV-4 | A transient failure retries with exponential backoff (30 s base, 1 h cap, Retry-After honoured) up to 6 attempts, then the row is dead. | must | existing | `notify/worker.py:249-282`, `notify/settings.py:31-33`; `test_worker.py::test_retry_with_exponential_backoff_then_dead_letter`, `::test_backoff_is_capped_and_honours_retry_after` |
| REQ-NOTIF-DELIV-5 | A channel that raises is recorded as a retry and the worker pass goes on; a failed pass never stops the worker loop. | must | existing | `notify/worker.py:93-100`, `:236-239`; `test_worker.py::test_a_raising_channel_is_a_retry_not_a_crash` |
| REQ-NOTIF-DELIV-6 | `stonks serve` delivers only while no scheduler delivers (`deliver_in_serve = "auto"`), checked before every pass. | must | existing | `config.py:452`, `config/default.toml:526-531`; `tests/integration/notify/test_serve_delivery.py` |
| REQ-NOTIF-DELIV-7 | A delivery whose age passes its category TTL is marked expired and not sent, so a stale signal or price alert never arrives hours late on email, webhook or Telegram. | must | partial | TTL is sent to push services only (`notify/webpush.py:220`). Email, webhook and Telegram retries run up to about 3 h of backoff and deferred rows wait out quiet hours with no expiry check (`notify/worker.py:118-141`). Source: RFC 8030 TTL https://www.rfc-editor.org/rfc/rfc8030, never stall rule |
| REQ-NOTIF-DELIV-8 | High urgency deliveries are claimed before normal and low ones in every worker pass. | should | new | The claim orders by `next_attempt_at, id` only (`notify/worker.py:153`). Source: never stall rule |
| REQ-NOTIF-DELIV-9 | Outbox, delivery and feed rows older than 180 days (a setting) are pruned by a scheduled job, with dead rows kept for 30 days for diagnosis. A person can clear their own feed, which hides the rows for them while the audit log keeps its copy. | should | existing | `src/stonks/notify/retention.py` (`STONKS_NOTIFY_RETENTION_DAYS`, `STONKS_NOTIFY_DEAD_KEEP_DAYS`) run by the daily `account_cleanup` job (`src/stonks/signup/cleanup.py`); `clear_feed` in `src/stonks/notify/service.py`, `POST /api/notifications/clear`, Clear feed in `web/src/app/pages/notifications/notification-feed.ts`; `tests/integration/notify/test_feed_retention_and_webhook_secret.py`. Source: privacy and disk rules, `docs/runbooks/disk-full.md`; Owner NOTIF2 (2026-12-06) |
| REQ-NOTIF-DELIV-10 | The Telegram channel sends to Telegram at most 25 messages per second across chats and at most 1 per second per chat, queueing the rest. | should | partial | 429 with `retry_after` is retried (`telegram/api.py:148-153`, `telegram/channel.py:78-79`), but there is no pacing before the limit is hit. Source: https://core.telegram.org/bots/faq, https://grammy.dev/advanced/flood |
| REQ-NOTIF-DELIV-11 | At send time the worker cancels (status `cancelled`, not `dead`) any row whose recipient is disabled, whose channel the person turned off for that category after publish, or whose push device or Telegram link is gone. | must | new | (critic) Delivery rows are fixed at publish (`notify/router.py:184-222`) and the claim reads only `notification_deliveries` (`notify/worker.py:146-158`), so a muted channel, an unlinked chat or a disabled user still gets rows already queued, including quiet hours backlogs. See REQ-NOTIF-SEC-3. |
| REQ-NOTIF-DELIV-12 | While a worker runs, a due delivery is attempted within 10 s, and publish to push-service hand-off is under 15 s at p95 for a burst of 500 deliveries. | should | partial | (critic) The idle wait is 5 s (`notify/worker.py:86`) and the batch is 100 (`notify/settings.py:35`), so the bound holds by design, but no test or benchmark proves it. |
| REQ-NOTIF-DELIV-13 | After the worker was down longer than a category TTL (outage, restore from backup), rows past TTL expire and each person gets one feed note "N notifications were not delivered while delivery was down", never a flood of old alerts. | should | new | (critic) Depends on REQ-NOTIF-DELIV-7. `stonks backup restore` restores `notification_deliveries` with pending rows as they were. |
| REQ-NOTIF-DELIV-14 | Every delivery row keeps its attempts, last redacted error, sent or dead time and channel, and a person can list their own deliveries of the last 30 days with that status. | should | partial | (critic) Columns exist (`notify/worker.py:284-303`, migration `012_notify.sql`, `057_delivery_claims.sql`); no API or console view reads them per person (only `production/soak.py`). |

## 3. In-app feed (FEED)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-FEED-1 | Every published event writes a feed row for each recipient whatever their channel choices or quiet hours. | must | existing | `notify/router.py:184-192`; `test_router.py::test_no_devices_no_push_rows_but_inapp_always` |
| REQ-NOTIF-FEED-2 | A person sees only their own feed, newest first, paged by `before_id` with at most 200 rows a page. | must | existing | `notify/service.py:488-508`, `api/routers/notifications.py:150-161`; console "Show older" `web/src/app/pages/notifications/notification-feed.ts:178` |
| REQ-NOTIF-FEED-3 | A person can mark one, several or all of their own notifications read, and ids of other people are ignored. | must | existing | `notify/service.py:528-544` |
| REQ-NOTIF-FEED-4 | The unread count shows in the top bar and sidebar bell, polls every 60 s while the tab is visible, pauses while hidden and keeps the last count when a read fails. | must | existing | `web/src/app/core/notify/notification-feed.service.ts:7-10`, `:43-70` |
| REQ-NOTIF-FEED-5 | A viewer can mark their own notifications read in the console, matching the API, which allows it with the read permission. | must | partial | API allows viewers (`api/routers/notifications.py:164-173`), but the console disables Mark read and Mark all read without `notifications.manage` (`web/src/app/pages/notifications/notification-feed.ts:87`, `:159`, `:345`, `:413`). |
| REQ-NOTIF-FEED-6 | The feed can be filtered by category (signal, order, risk, system, price, event, screen) as well as unread. | should | partial | Only All and Unread exist (`notification-feed.ts:325`). Source: NN/g notification types https://www.nngroup.com/articles/push-notification/ |
| REQ-NOTIF-FEED-7 | Risk and order rows in the feed show the PAPER or LIVE stamp of their portfolio. | must | new | Feed rows hold no mode (`notify/service.py:511-525`). Source: paper vs live rule. (critic) Console half of REQ-NOTIF-ROUTE-11; test them together. |
| REQ-NOTIF-FEED-8 | A newly arrived high urgency notification is announced to screen readers through a polite live region, without moving focus. | should | new | Source: WCAG 2.2 SC 4.1.3 https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html |
| REQ-NOTIF-FEED-9 | Feed rows keep 44 px touch targets for Mark read and Open on phones. | must | existing | `notification-feed.ts:290`. Source: memory rule UI mobile-responsive |
| REQ-NOTIF-FEED-10 | The feed shows a loading skeleton, an error state with retry that keeps rows already shown, and an empty state that tells a first-time person what will appear and links to alert settings. | must | existing | (critic) `notification-feed.ts:97-123`, `:316` (`emptyMessage`). Retry wording and the first-time link to verify in `notifications.page.spec.ts`. |
| REQ-NOTIF-FEED-11 | Opening a notification from a push, an email or a Telegram link marks its feed row read. | could | new | (critic) The push click navigates only (`notify/webpush.py:119-121`, `onActionClick`); no `notificationClicks` handler in `web/src/app` (grep). |
| REQ-NOTIF-FEED-12 | With 100 000 feed rows for one person, a feed page of 50 rows and the unread count each answer in under 200 ms server time. | should | new | (critic) Index `idx_alerts_user (user_id, id)` exists (`migrations_sqlite/051_smaller_comforts.sql:61`); no benchmark. Retention (REQ-NOTIF-DELIV-9) bounds the size. |
| REQ-NOTIF-FEED-13 | The bell has an accessible name that includes the unread count, every feed action is keyboard reachable, and a category is never shown by glyph or colour alone. | should | new | (critic) `category-glyph.ts` renders icons; no test of an accessible name. Source: WCAG 2.2 SC 1.4.1 and 4.1.2 https://www.w3.org/WAI/WCAG22/Understanding/ |

## 4. Preferences, quiet hours and digest (PREF)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-PREF-1 | A trader can turn each channel on or off per category, and a per-strategy choice overrides the category choice. | must | existing | `notify/prefs.py:113-136`, `notify/service.py:382-437`; `test_router.py::test_preferences_turn_channels_off_and_on`, `::test_strategy_specific_preference_wins` |
| REQ-NOTIF-PREF-2 | A trader can mute or unmute one followed strategy's signals from the strategy page and from the alert settings page. | should | partial | The API takes `strategy_id` (`notify/service.py:406-409`) but the console only writes category rows with no strategy (`web/src/app/shared/ui/notification-prefs.ts:688`, `:701`). |
| REQ-NOTIF-PREF-3 | Only channels the install can send on are offered (Telegram only with a bot token, push only with VAPID keys). | must | existing | `notify/channels.py:78-82`, `telegram/channel.py:50-52`, `notify/service.py:361-373` |
| REQ-NOTIF-PREF-4 | Quiet hours are a daily window in the person's own time zone that may cross midnight, and start equal to end means none. | must | existing | `notify/quiet.py:50-56`; `tests/unit/test_notify_quiet_hours.py::test_window_across_midnight_in_user_zone`, `::test_equal_start_and_end_means_no_quiet_hours` |
| REQ-NOTIF-PREF-5 | During quiet hours low and normal deliveries wait until the window ends and high urgency always goes. | must | existing | `notify/worker.py:118-128`; `test_worker.py::test_quiet_hours_defer_normal_until_the_window_ends`, `::test_high_urgency_bypasses_quiet_hours` |
| REQ-NOTIF-PREF-6 | Deliveries held by quiet hours that come due together for one channel and target go out as one "N notifications while you were away" message. | must | existing | `notify/worker.py:129-141`, `notify/events.py:406-420`; `test_worker.py::test_deferred_backlog_goes_out_as_one_digest` |
| REQ-NOTIF-PREF-7 | The quiet hours end is never in the past across DST gaps and folds, and an unknown stored zone falls back to UTC with a log line. | must | existing | `notify/quiet.py:30-37`, `:58-71`; `test_notify_quiet_hours.py::test_dst_spring_forward_end_in_the_gap`, `::test_unknown_zone_falls_back_to_utc` |
| REQ-NOTIF-PREF-8 | A person can switch each upcoming event kind (earnings, ex-dividend, economic releases) off entirely, and economic alerts follow chosen countries (default from portfolio currencies, at most 30) at a chosen minimum importance (default high). | must | existing | `notify/prefs.py:179-198`, `:232-256`, `:266-275`; `tests/integration/notify/test_economic_alerts.py` |
| REQ-NOTIF-PREF-9 | A person can send themself a test notification on every channel they turned on, at most once a minute. | must | existing | `app/notifications.py:407-440`, `api/routers/notifications.py:176-190` |
| REQ-NOTIF-PREF-10 | A person can pause all non-high notifications for 1 h, 8 h, until tomorrow's open or until they resume, from the bell menu in two taps. | should | new | Only fixed daily quiet hours exist (`notify/quiet.py`). Source: alert fatigue, AHRQ PSNet https://psnet.ahrq.gov/primer/alert-fatigue |
| REQ-NOTIF-PREF-11 | The settings page shows, per category, how many notifications the person got in the last 7 days, so a noisy category can be found and muted. | could | new | Source: alert fatigue measurement from a baseline https://academic.oup.com/jamia/article/25/5/476/4569609 |
| REQ-NOTIF-PREF-12 | An optional daily digest mode per category sends one summary at a chosen local time in place of single deliveries. | could | new | Source: MDN push best practices https://developer.mozilla.org/docs/Web/API/Push_API/Best_Practices |
| REQ-NOTIF-PREF-13 | A first-time person sees one setup card (push on this device, link Telegram, email) with the feed always on, can skip it, and it does not return once any channel is set or it was dismissed. | should | new | (critic) No onboarding for alerts found in `web/src/app/pages/notifications/`. Ties to the no-broker path (REQ-NOTIF-TRADE-2): Telegram linking is the step that makes signal alerts reach the phone. |
| REQ-NOTIF-PREF-14 | When the install can send on no outside channel (no VAPID keys, no SMTP, no bot token), the settings page says that only the in-app feed works and names what the admin must set. | should | partial | (critic) Unavailable channels are hidden (`notify/service.py:361-373`) but nothing explains an empty list. |
| REQ-NOTIF-PREF-15 | The category by channel grid stacks to one column at 320 px, and every toggle's label states category, channel and on or off to screen readers. | should | new | (critic) `web/src/app/shared/ui/notification-prefs.ts`; no phone or a11y test cited. Source: memory rule UI mobile-responsive, WCAG 2.2 SC 4.1.2 |

## 5. Web push (PUSH)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-PUSH-1 | Web Push uses one VAPID P-256 key pair per install from the environment, refuses a mismatched pair or a subject that is not `mailto:` or `https:`, and then offers no key to browsers. | must | existing | `notify/webpush.py:170-185`, `:301-305`; `tests/unit/test_notify_webpush.py::test_from_settings_refuses_a_mismatched_pair`, `::test_vapid_public_key_only_when_push_works` |
| REQ-NOTIF-PUSH-2 | A subscription is accepted only for an https endpoint on a known push service host with a valid P-256 key and a 16 byte auth secret. | must | existing | `notify/service.py:45-51`, `:163-191` |
| REQ-NOTIF-PUSH-3 | A person keeps at most 10 active devices and the oldest is retired beyond that; a browser re-registered by another user moves to them with an audit row. | must | existing | `notify/service.py:222-266`, `notify/settings.py:39` |
| REQ-NOTIF-PUSH-4 | The push payload holds title, one line, an app-relative link and the category, and stays under 3072 bytes before encryption. | must | existing | `notify/webpush.py:57`, `:104-131`; `test_notify_webpush.py::test_payload_never_exceeds_the_limit` |
| REQ-NOTIF-PUSH-5 | Each push sets TTL by category, Urgency, and a hashed Topic from the dedupe key so a newer message replaces an undelivered older one. | must | existing | `notify/webpush.py:211-222`, `notify/events.py:270-278`, `:304-311`; `test_notify_webpush.py::test_send_encrypts_signs_and_sets_headers`. Source: https://www.rfc-editor.org/rfc/rfc8030 |
| REQ-NOTIF-PUSH-6 | A 404 or 410 revokes the subscription, 429 and 5xx retry, other 4xx are dead, and 5 failures in a row disable the device and tell the person in the feed. | must | existing | `notify/webpush.py:225-233`, `:260-298`; `test_notify_webpush.py::test_push_service_statuses` |
| REQ-NOTIF-PUSH-7 | On iPhone and iPad in Safari the console asks the person to add the app to the Home Screen before it offers push. | must | existing | `web/src/app/core/pwa/notification-permission.service.ts:46-50`, `:79`. Source: https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers |
| REQ-NOTIF-PUSH-8 | The console asks for push permission only after a person action that explains what will be sent, never on first load. | must | partial | The permission service waits for a call (`notification-permission.service.ts:93`); no test proves no page calls it on load. Source: NN/g mistake "asking at first launch" https://www.nngroup.com/articles/push-notification/ |
| REQ-NOTIF-PUSH-9 | A person sees each device with its browser, last success and failure count, and can remove any device. | must | existing | `notify/service.py:326-351`, `api/routers/notifications.py:45-97`, `web/src/app/pages/notifications/push-devices.ts` |
| REQ-NOTIF-PUSH-10 | Only high urgency pushes set `requireInteraction`; all others close on their own. | must | existing | `notify/webpush.py:115`. Source: MDN, interaction-requiring notifications sparingly https://developer.mozilla.org/docs/Web/API/Push_API/Best_Practices |
| REQ-NOTIF-PUSH-11 | When the device was revoked by the server (gone or failures), the console offers a one-tap re-subscribe on the next visit. | should | partial | The person is told in the feed (`notify/webpush.py:288-298`); there is no re-subscribe prompt tied to that state. |
| REQ-NOTIF-PUSH-12 | When the browser has push blocked, the console says so, shows how to unblock it for that browser, and never asks again by itself. | should | partial | (critic) The service knows the `denied` state (`web/src/app/core/pwa/notification-permission.service.ts:47`); the guidance text and a no-reprompt test were not found. |
| REQ-NOTIF-PUSH-13 | Rotating the VAPID key pair re-subscribes each device on its next visit without a prompt, and health shows how many devices are still on the old key. | should | new | (critic) One key pair per install (REQ-NOTIF-PUSH-1); a change makes every subscription fail with 401 or 403 and, after 5 failures, disable (REQ-NOTIF-PUSH-6) with no recovery path. Source: RFC 8292 https://www.rfc-editor.org/rfc/rfc8292 |

## 6. Email and personal webhook (MAIL)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-MAIL-1 | Email is off unless SMTP host and sender are set, and each mail holds the title, body, an absolute link built from the public base URL and a line saying why it was sent. | must | existing | `notify/smtp.py:55-78` |
| REQ-NOTIF-MAIL-2 | SMTP 5xx and refused recipients are dead, authentication and 4xx and network errors retry, and errors are redacted. | must | existing | `notify/smtp.py:80-103`; `tests/unit/test_notify_smtp.py` |
| REQ-NOTIF-MAIL-3 | Each alert email carries `List-Unsubscribe` and `List-Unsubscribe-Post` headers that turn email off for that category in one click. | could | new | Source: RFC 8058 https://www.rfc-editor.org/rfc/rfc8058 |
| REQ-NOTIF-MAIL-4 | A personal webhook must be a public https URL, is stored write-only and shown redacted, is resolved and pinned to a public address on every send, and never follows a redirect. | must | existing | `notify/service.py:460-482`, `notify/channels.py:187-246` |
| REQ-NOTIF-MAIL-5 | Each webhook request carries an HMAC signature header over the body with a per-user secret, so the receiver can prove it came from Stonks. | should | existing | `X-Stonks-Signature-256: sha256=<hex>` (`src/stonks/notify/webhook.py`, `sign_body`); the secret is made when the webhook is set, shown once and rotatable (`src/stonks/notify/service.py`, `POST /api/notifications/webhook/secret`); `tests/unit/test_notify_events.py::test_webhook_channel_signs_the_exact_body_with_the_persons_secret`, `tests/integration/notify/test_feed_retention_and_webhook_secret.py`. Source: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries; Owner NOTIF7 (2026-12-06) |
| REQ-NOTIF-MAIL-6 | The webhook body is a documented, versioned JSON schema of domain fields (category, level, title, body, deep_link), never a vendor shape. | should | partial | Fields are domain terms (`notify/channels.py:237`) but the schema is not documented or versioned. Source: CLAUDE.md vendor-agnostic schemas |
| REQ-NOTIF-MAIL-7 | A webhook send times out after 5 s and an email send after its SMTP timeout, and either outcome is a retry, so a slow receiver never holds a worker pass. | must | existing | (critic) `notify/channels.py:202`, `:227`; `notify/smtp.py:109-111`. |
| REQ-NOTIF-MAIL-8 | An alert email address other than the verified account address gets a confirmation link before any delivery, so no person can send Stonks mail to a stranger. | must | new | Intent review: abuse protection |

## 7. Telegram (TG)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-TG-1 | The bot token lives only in the environment, the channel runs whenever it is set, and the command bot polls only when `[telegram] enabled` is also true. | must | existing | `telegram/settings.py:1-44`, `telegram/channel.py:50-59`; `tests/unit/telegram/test_channel.py::test_built_only_with_the_env_token` |
| REQ-NOTIF-TG-2 | A chat links to an account only with a one-time 8-character code (stored hashed, 10 min default, older codes retired), one chat per user and one user per chat. | must | existing | `telegram/links.py:25-26`, `:72-132`; `tests/unit/telegram/test_links.py::test_code_is_stored_hashed_and_works_once`, `::test_one_chat_one_user` |
| REQ-NOTIF-TG-3 | The bot answers private chats only, and an unlinked chat can only use /start, /link and /help. | must | existing | `telegram/commands.py:106-121`; `tests/integration/app/multiuser/test_telegram.py::test_group_chats_are_refused` |
| REQ-NOTIF-TG-4 | Every command acts as the linked user with that user's role and no fresh second factor, so step-up actions stay in the web app. | must | existing | `telegram/commands.py:63-79` |
| REQ-NOTIF-TG-5 | /kill engages a user-scope kill switch only after the exact text KILL ALL within 2 minutes, a viewer is refused, and resume needs the web app. | must | existing | `telegram/commands.py:255-284`; `test_telegram.py::test_kill_needs_the_typed_confirmation`, `::test_viewer_kill_is_refused`, `::test_kill_confirmation_expires`. Source: P40 |
| REQ-NOTIF-TG-6 | A 403 or "chat not found" unlinks the chat with an audit row, 429 and 5xx retry with Telegram's retry_after, other errors are dead. | must | existing | `telegram/channel.py:69-96`; `test_channel.py::test_blocked_bot_is_gone_and_unlinks` |
| REQ-NOTIF-TG-7 | One failing update is logged and skipped, the update offset is saved after each update, and a failed poll backs off before the next. | must | existing | `telegram/bot.py:42-65`, `:118-125` |
| REQ-NOTIF-TG-8 | /status, /today and /positions label each portfolio PAPER or LIVE and show its name, not only its id. | must | new | Replies print `Portfolio {pid}` only (`telegram/commands.py:185`, `:204`, `:223`). Source: paper vs live rule |
| REQ-NOTIF-TG-9 | /today uses the person's own time zone for "today", not UTC. | should | partial | It uses the UTC date of the clock (`telegram/commands.py:190`). Source: owner region rule (Europe/Berlin), `users.timezone` |
| REQ-NOTIF-TG-10 | The link screen tells the person that bot chats are not end-to-end encrypted and that /positions and /today reveal holdings and P&L in that chat. | should | new | Replies hold amounts (`telegram/commands.py:218-230`) while push payloads are kept free of amounts (`notify/events.py:1-7`). Source: https://telegram.org/faq (secret chats are user-to-user only) |
| REQ-NOTIF-TG-11 | Notification messages show inline buttons (Open, Mute this strategy for a day) and never a button that trades. | could | new | Messages are plain text with the link as text (`telegram/channel.py:29-35`). Source: https://core.telegram.org/bots/features#inline-keyboards |
| REQ-NOTIF-TG-12 | The pending /kill confirmation survives a bot restart or fails closed with "send /kill again". | should | partial | It lives in memory (`telegram/commands.py:99-100`), so a restart drops it; the next KILL ALL then reads as an unknown command, which is safe but unexplained. |
| REQ-NOTIF-TG-13 | No bot message exceeds Telegram's 4096 character limit, and long lists show the first rows and how many more there are. | must | existing | (critic) `telegram/api.py:18`, `:64` (cut with an ellipsis), `telegram/commands.py:168` (`MAX_ROWS`). |
| REQ-NOTIF-TG-14 | A bot token that Telegram refuses (401) raises one system alert to admins, stops Telegram sends until the token changes, and the link screen says Telegram is unavailable. | should | new | (critic) A 401 falls under "other errors are dead" (REQ-NOTIF-TG-6), so every queued Telegram row dies one by one with no operator signal. |
| REQ-NOTIF-TG-15 | /link accepts at most 5 wrong codes per chat in 10 minutes and then asks the person to wait. | could | new | (critic) No attempt limit in `telegram/links.py`; the 8-character code and 10 minute life make guessing hard, so this is defence in depth. |

## 8. Trading and risk alerts (TRADE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-TRADE-1 | A signal reaches each enabled notify-mode subscriber once per strategy, ticker, kind and as-of date, naming the strategy, the action, the reason and the decision date, never sizes or prices. | must | existing | `notify/router.py:258-309`; `test_router.py::test_notify_signal_is_minimal_and_idempotent_per_as_of` |
| REQ-NOTIF-TRADE-2 | A trader with no broker at all can follow a strategy in notify mode and get its signals on Telegram only. | must | existing | `notify/events.py:340-342` (subscribers), `telegram/channel.py:40-41` (on by default). Source: PRODUCT.md line 24, memory "no-broker path must work" |
| REQ-NOTIF-TRADE-3 | A halt trip notifies the portfolio owner, the user, or all admins for a global halt, at error level, high urgency when it covers a real-money portfolio or no single portfolio (normal for a paper one, REQ-NOTIF-TRADE-10), and a send failure never undoes the halt. | must | existing | `src/stonks/production/halts.py` (`notify_trip`); urgency rule in `src/stonks/notify/router.py`. Source: P40 |
| REQ-NOTIF-TRADE-4 | Orders waiting for approval send the owner a normal urgency push with the count and portfolio name, without tickers or amounts (only halts, rejections, drift and failures bypass quiet hours, NOTIF8). | must | existing | `src/stonks/production/tick.py` (`_notify_awaiting`) |
| REQ-NOTIF-TRADE-5 | Broker rejections, auto pauses, broker health, margin, live gate, quit rule and risk metric breaches publish to the owner through the router and never raise into the tick. | must | existing | `production/tick.py:1807-1815`, `:2085-2117`; producers at `production/auto_pause.py:197`, `production/broker_health.py:400-476`, `production/live/margin.py:186`, `production/live/gates.py:362`, `production/quit_rule.py:281`, `production/risk_metrics.py:726` |
| REQ-NOTIF-TRADE-6 | A live book's fill notifies the owner by default (normal urgency, respecting quiet hours) naming the portfolio, side and ticker, deduped per order; paper fills send nothing and appear only in the daily summary. | should | existing | `fill` category, `src/stonks/production/fill_alerts.py` called from `reconcile_orders` (`src/stonks/execution/reconcile.py`); `tests/integration/notify/test_fill_alerts.py`. Source: `docs/design/accounts-and-modes.md` section 7; Owner NOTIF3, EXEC9 (2026-12-06) |
| REQ-NOTIF-TRADE-7 | An alert body never names more tickers than the screen alert cap (5) and never states an amount, so push services and mail relays see no holdings. | must | partial | Rejections list every rejected ticker (`production/tick.py:1811`). Source: `notify/events.py:1-7`, `docs/design/accounts-and-modes.md` section 7 |
| REQ-NOTIF-TRADE-8 | An admin gets the operator alert of a portfolio problem as counts only, never another trader's holdings. | must | existing | `production/tick.py:2095-2097` (owner gets detail, admins counts). Source: memory accounts policy "admin totals only" |
| REQ-NOTIF-TRADE-9 | Clearing or resuming a halt notifies the same audience as the trip, naming who did it, the reason and the PAPER or LIVE scope, deduped per halt id. | should | new | (critic) `production/halts.py` publishes only on trip (`notify_trip`, `:468-500`); `clear_halt` (`:338`) and resume publish nothing, so an owner never learns trading restarted. Source: P40 |
| REQ-NOTIF-TRADE-10 | Halts, rejected orders, drift and failures about a LIVE book are high urgency, so they bypass quiet hours and reach the fallback channels; live fills stay normal urgency and respect quiet hours. | must | existing | The router publishes any event about a paper portfolio as normal (`_paper_is_never_high` in `src/stonks/notify/router.py`); rejections and unreconciled orders ask for high (`src/stonks/production/tick.py`, `_alert_owner`); approvals are normal; `tests/integration/notify/test_fill_alerts.py::test_a_paper_portfolio_event_is_never_high_urgency`, `::test_a_real_money_portfolio_event_stays_high`. Owner NOTIF8 (2026-12-06) |
| REQ-NOTIF-TRADE-11 | Strategy signal alerts state the strategy's status (On trial or Approved) and the book's PAPER or LIVE stamp. They carry no urgency words ("now", "hurry", countdowns). On trial signals say they come from an untested strategy. | must | new | Intent review: Intent anti-pattern catalog (urgency fabrication), PRODUCT.md Principle 1 |

## 9. Price alerts (PRICE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-PRICE-1 | A trader can create a price alert on one ticker or on every ticker of one of their own watchlists, for crosses above, crosses below, or a move of at least N percent over D calendar days. | must | existing | `price_alerts/evaluate.py:46-60`, `app/price_alerts.py:191-231`; `tests/unit/test_price_alerts.py::test_a_watchlist_rule_checks_each_ticker_of_its_owners_list` |
| REQ-NOTIF-PRICE-2 | A crossing fires only when the price passed the level between two checks, and a move fires when it becomes true, not on every check while it stays true. | must | existing | `price_alerts/evaluate.py:114-134`; `test_price_alerts.py::test_crosses_above_fires_only_when_the_level_is_passed`, `::test_moves_pct_does_not_fire_again_while_it_stays_true` |
| REQ-NOTIF-PRICE-3 | Closes before a split are put in today's share terms, so a split never fires an alert. | must | existing | `price_alerts/evaluate.py:259-264`, `:285-298`; `test_price_alerts.py::test_a_split_between_two_closes_fires_nothing` |
| REQ-NOTIF-PRICE-4 | A run reads only closes on or before its as-of date, skips an observation a rule already saw, and records each firing once. | must | existing | `price_alerts/evaluate.py:207-223`, `:254-256`, `:317-332`; `test_price_alerts.py::test_a_run_fires_once_publishes_and_remembers`. Source: P12 |
| REQ-NOTIF-PRICE-5 | A failing publish is logged and never stops the run, and the event stays recorded. | must | existing | `price_alerts/evaluate.py:348-354`; `test_price_alerts.py::test_a_failing_publish_never_stops_the_run` |
| REQ-NOTIF-PRICE-6 | A person keeps at most 200 price alerts; viewers can list them and their events but only traders can create, change or delete. | must | existing | `app/price_alerts.py:40`, `:174-260`; `tests/integration/app/multiuser/test_price_alerts_api.py` |
| REQ-NOTIF-PRICE-7 | Price alerts can be managed from the console, the CLI and MCP tools, all through the same service. | must | existing | `web/src/app/pages/notifications/price-alerts.page.ts`, `cli_price_alerts.py`, `mcp/tools/price_alerts.py:38-115` |
| REQ-NOTIF-PRICE-8 | Each rule has a trigger mode, once by default (then it switches itself off) or every time with a cooldown, plus an optional expiry date. | should | existing | `trigger_mode`, `cooldown_hours` (24 by default for every), `expires_on` (`src/stonks/store/migrations_sqlite/073_notify_decisions.sql`, `src/stonks/price_alerts/evaluate.py`, `src/stonks/app/price_alerts.py`, CLI, MCP, `web/src/app/pages/notifications/price-alert-editor.ts`); rules made before stay every time; `tests/unit/test_price_alerts.py::test_a_once_rule_fires_once_then_turns_itself_off`, `::test_an_every_rule_waits_its_cooldown`, `::test_a_rule_past_its_end_date_is_not_checked_and_turns_off`. Source: TradingView https://www.tradingview.com/support/solutions/43000474415; Owner NOTIF4 (2026-12-06) |
| REQ-NOTIF-PRICE-9 | After a crossing fires, the same rule fires again only after the price has moved back past the level by a band (default 0.5 percent), so a price hovering at the level does not alert every day. | should | new | Source: alert fatigue from repeated alerts https://pmc.ncbi.nlm.nih.gov/articles/PMC5387195/ |
| REQ-NOTIF-PRICE-10 | A firing's deep link opens the ticker's page with the rule highlighted, not only the price alert list. | should | partial | The link is `/notifications/price-alerts` for all firings (`price_alerts/evaluate.py:344`). |
| REQ-NOTIF-PRICE-11 | Each price alert states that it checks daily closes after the close ingest (session close plus 40 min), and the firing says "on the close of DATE". | must | partial | The detail says "was X, now Y" without the date (`price_alerts/evaluate.py:126`); the job time is in `scheduling/config.py:158-163` but not shown to the person. Source: research (traders expect intraday alerts unless told otherwise) |
| REQ-NOTIF-PRICE-12 | When intraday streaming is on, price alerts are checked on 1m bars through the same `check` function; otherwise they are checked on daily closes. | should | new | `check` is pure and meant for quotes later (`price_alerts/evaluate.py:14-17`); streaming is off by default (`docs/design/intraday.md`).; Owner NOTIF6 (2026-12-06) |
| REQ-NOTIF-PRICE-13 | A rule whose ticker had no close in the run is reported in the run summary and, after 5 runs in a row, flagged on the rule in the console. | should | partial | The summary counts `skipped_no_price` (`price_alerts/evaluate.py:249-251`) but nothing is shown per rule. |
| REQ-NOTIF-PRICE-14 | Creating a rule on a ticker with no daily bars in the lake warns the person and offers to fetch them, instead of saving a rule that can never fire. | should | new | (critic) `app/price_alerts.py:99` checks only ticker vs watchlist; no lake lookup. See `universe ensure` in `docs/universes.md`. |
| REQ-NOTIF-PRICE-15 | The editor shows the last close with its date and currency next to the level, and the firing text states the level in the instrument's currency. | should | new | (critic) `web/src/app/pages/notifications/price-alert-editor.ts`, `price-alert-text.ts`; no currency in the firing detail (`price_alerts/evaluate.py:126`). Ties to per-portfolio currency (FX area). |
| REQ-NOTIF-PRICE-16 | A full run of the 200 rule cap for 20 people, watchlist rules included, finishes within 2 minutes and never holds the lake writer. | should | new | (critic) The job reads closes per rule (`price_alerts/evaluate.py:207-223`); no benchmark. Interaction: runs on the scheduler next to the tick (`scheduling/config.py`). |

## 10. Screen alerts (SCREEN)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-SCREEN-1 | A saved screen can alert its owner daily or weekly on a chosen weekday, with names that newly match since the last run. | must | existing | `screener/alerts.py:1-20`, `:90-97`; `tests/unit/test_screen_alerts.py::test_new_names_notify_the_owner_once` |
| REQ-NOTIF-SCREEN-2 | The first run stores a baseline and sends nothing. | must | existing | `screener/alerts.py:10-11`; `test_screen_alerts.py::test_first_run_sets_a_baseline_and_sends_nothing` |
| REQ-NOTIF-SCREEN-3 | An alert runs at most once per as-of day, a failing screen records its error and the others still run. | must | existing | `screener/alerts.py:93-94`; `test_screen_alerts.py::test_a_failing_screen_records_the_error_and_the_rest_still_run` |
| REQ-NOTIF-SCREEN-4 | The notification names at most 5 tickers and the count of the rest. | must | existing | `screener/alerts.py:43`, `:202-216`; `test_screen_alerts.py::test_the_event_names_at_most_a_few_tickers` |
| REQ-NOTIF-SCREEN-5 | The screen runs point in time on the alert's as-of date. | must | existing | `screener/alerts.py:147` (runner gets `as_of`); `docs/universes.md#screener`. Source: P12 |
| REQ-NOTIF-SCREEN-6 | A weekly alert whose weekday is a market holiday runs on the next trading day of that week. | should | new | `is_due` checks the weekday only (`screener/alerts.py:95-96`) and the job runs on sessions (`scheduling/config.py:164-169`), so a holiday skips the week. |
| REQ-NOTIF-SCREEN-7 | A person can also be told when names drop out of a screen, as a per-alert option. | could | new | Only new matches notify (`screener/alerts.py:166`). |
| REQ-NOTIF-SCREEN-8 | Deleting a saved screen or its owner deletes its alert and match history. | must | existing | (critic) `migrations_sqlite/051_smaller_comforts.sql:159-161` (`ON DELETE CASCADE`). |
| REQ-NOTIF-SCREEN-9 | A screen alert that fails 3 runs in a row tells its owner once in the feed with the plain error, and the alert page shows the last error. | should | new | (critic) Errors are recorded per run (`screener/alerts.py:15`, REQ-NOTIF-SCREEN-3) but the owner is never told. |

## 11. Upcoming event alerts (EVENT)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-EVENT-1 | After each calendar refresh, each person gets one low urgency notification per upcoming earnings, ex-dividend or economic release on tickers they hold or watch, once per kind, ticker and date. | must | existing | `calendars/alerts.py:1-17`, `:97-106` |
| REQ-NOTIF-EVENT-2 | A new event kind is one module under `calendars/alert_kinds/`, discovered by the registry. | must | existing | `calendars/alerts.py:19-35`. Source: P43 |
| REQ-NOTIF-EVENT-3 | Event alerts are offered as price alert rule types ("earnings in N days") in the price alert editor. | could | new | Hook noted but not wired (`calendars/alerts.py:13-16`). |
| REQ-NOTIF-EVENT-4 | An event alert states the date in the person's own time zone and, for earnings, before or after the market, using the normalized `before_after_market` value. | should | new | (critic) Source: CLAUDE.md vendor-agnostic schemas (normalized literals), owner region rule. Not checked in `calendars/alert_kinds/`. |
| REQ-NOTIF-EVENT-5 | A moved event (new earnings date) sends one update naming the new date, and a cancelled one sends nothing more. | could | new | (critic) The dedupe key is per kind, ticker and date (REQ-NOTIF-EVENT-1), so a moved date fires as a fresh alert with no hint that it replaced the old one. |

## 12. Briefings (BRIEF)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-BRIEF-1 | Briefings are off twice by default: for the install and per person. | must | existing | `assistant/briefings.py:48-60`, `config/default.toml` `[assistant.briefings]`; `tests/integration/app/test_briefings.py::test_prefs_are_off_until_a_person_turns_them_on`, `::test_off_by_default_skips_the_run` |
| REQ-NOTIF-BRIEF-2 | A briefing runs as the person with the read scope only and a research-only gate, so it can never write. | must | existing | `app/briefings.py:124-153`; `test_briefings.py::test_a_run_briefs_only_who_asked_with_read_tools_only` |
| REQ-NOTIF-BRIEF-3 | The pre-open briefing runs 45 min before the open and the post-close one 100 min after the close, and neither is caught up late. | must | existing | `scheduling/config.py:291-306` |
| REQ-NOTIF-BRIEF-4 | One person's failed briefing never stops the others, and the run reports people, sent and failed. | must | existing | `app/briefings.py:109-122` |
| REQ-NOTIF-BRIEF-5 | The push, email and Telegram copy of a briefing is a one-line teaser without amounts, and the full text opens in the app at that briefing's own conversation. | must | partial | The whole answer is sent as the body, cut to 240 characters with its P&L numbers (`app/briefings.py:155-162`, `notify/events.py:264`), and the link is `/assistant`, not the conversation. Source: `notify/events.py:1-7` payload rule |
| REQ-NOTIF-BRIEF-6 | No briefing is sent on a day the person's markets are closed. | should | partial | The session trigger skips non-sessions of the scheduler's calendar (`scheduling/config.py:293-305`), not each person's markets. |
| REQ-NOTIF-BRIEF-7 | A briefing names each portfolio with its PAPER or LIVE stamp. | must | new | The prompt does not ask for it (`assistant/briefings.py` PROMPTS). Source: paper vs live rule |
| REQ-NOTIF-BRIEF-8 | Each person's briefing has a time budget (default 120 s), and a timed-out or failed briefing leaves one feed note for that person instead of nothing. | should | new | (critic) Failures are counted in the run summary only (`app/briefings.py:109-122`). |
| REQ-NOTIF-BRIEF-9 | When the local model is unreachable, the run sends no briefing to anyone and tells admins once per day. | must | new | (critic) Each person fails separately today (`app/briefings.py:109-122`); no install-level signal. Interaction: CHAT area, assistant settings. |

## 13. Roles and access (ROLE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-ROLE-1 | Changing preferences, the webhook, price and screen alerts and briefing switches needs `notifications.manage` (trader and admin); push devices, the Telegram link and quiet hours need only `notifications.self` (REQ-NOTIF-ROLE-2). | must | existing | `src/stonks/auth/policy.py`, `src/stonks/api/routers/notifications.py`, `src/stonks/app/briefings.py`; `tests/integration/app/multiuser/test_viewer_notifications.py::test_a_viewer_still_cannot_change_preferences_or_the_webhook` |
| REQ-NOTIF-ROLE-2 | A viewer can register push devices, link Telegram and set quiet hours for their own notifications, since these touch only themself. | should | existing | `notifications.self` for every role (`src/stonks/auth/policy.py`, `src/stonks/api/routers/notifications.py`, `src/stonks/api/routers/telegram.py`, `web/src/app/core/auth/permissions.ts`); `tests/integration/app/multiuser/test_viewer_notifications.py`, `tests/integration/app/multiuser/test_telegram.py::test_a_viewer_links_their_own_chat_and_no_token_is_503`. Owner NOTIF1 (2026-12-06) |
| REQ-NOTIF-ROLE-3 | Running the price alert or screen alert check on demand needs `operations.run` (admin). | must | existing | `api/routers/price_alerts.py:74-78`, `api/routers/screen_alerts.py:67-71`, `auth/policy.py:91` |
| REQ-NOTIF-ROLE-4 | Service principals have no notifications and get a clear error from every notification route. | must | existing | `notify/service.py:139-149` |
| REQ-NOTIF-ROLE-5 | No route lets anyone, an admin included, read another person's feed, preferences, push devices, deliveries or webhook URL. | must | partial | (critic) Reads are scoped to the calling principal (`notify/service.py:139-149`, `:488-508`) and no admin route was found, but no negative test was cited. Source: memory accounts policy "admin totals only" |
| REQ-NOTIF-ROLE-6 | A disabled user who comes back (enable) gets no backlog of what was published while they were disabled. | should | new | (critic) Follows from REQ-NOTIF-DELIV-11 and REQ-NOTIF-SEC-3. |

## 14. Operations and admin (OPS)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-OPS-1 | An operator can generate VAPID keys, send a test to one user and run one delivery pass from the CLI. | must | existing | `notify/__main__.py:48-129`; CLAUDE.md "python -m stonks.notify vapid-keygen\|test\|deliver" |
| REQ-NOTIF-OPS-2 | The health page shows the delivery backlog (pending older than 5 min), dead deliveries in the last 24 h per channel, and whether a worker is delivering. | must | new | Nothing outside `notify/` reads `notification_deliveries` except `production/soak.py` (grep). Source: never stall rule |
| REQ-NOTIF-OPS-3 | A health check raises a system alert to admins when no delivery has succeeded for 30 min while rows are due. | should | new | Source: never stall rule |
| REQ-NOTIF-OPS-4 | A person sees on their settings page, per channel, the last successful and last failed delivery with a plain reason. | should | partial | Push devices show `last_success_at` and `failure_count` (`notify/service.py:343-351`); email, webhook and Telegram show nothing. |
| REQ-NOTIF-OPS-5 | Halt trips and quit-rule alerts reach admins through the outbox channels whatever the global `[notify] backends` setting. | must | existing | `config/default.toml:519`, `notify/router.py:225-235` (`configured_router`), `production/halts.py:496` |
| REQ-NOTIF-OPS-6 | Health lists which outside channels the install can send on (push keys, SMTP, bot token) and shows a missing one as a warning, not an error. | should | new | (critic) Availability is computed for preferences only (`notify/service.py:361-373`). |
| REQ-NOTIF-OPS-7 | A person can resend a dead delivery from their settings page within 30 days, and the resend is rate limited like the test notification. | could | new | (critic) Dead rows stay dead (`notify/worker.py:249-282`). |

## 15. Privacy and security (SEC)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-NOTIF-SEC-1 | Push endpoints, keys, webhook URLs, the VAPID private key, SMTP password and bot token never appear in logs, errors or API answers. | must | existing | `notify/webpush.py:238-251`, `notify/smtp.py:119`, `telegram/channel.py:98-100`, `notify/base.py:221-229`; `test_notify_webpush.py::test_redact_scrubs_endpoint_keys_and_private_key` |
| REQ-NOTIF-SEC-2 | Linking, unlinking, push register, move and remove, preference, quiet hours and webhook changes each write an audit row. | must | existing | `telegram/links.py:90`, `:125-131`, `notify/service.py:234-266`, `:321-323`, `:436`, `:450-456`, `:480` |
| REQ-NOTIF-SEC-3 | Disabling a user stops every delivery to them at the next pass and unlinks their Telegram chat and revokes their push devices. | must | partial | Audiences skip inactive users (`notify/router.py:109`) and commands refuse them (`telegram/commands.py:70-71`), but queued rows still send (the claim does not read `users`, `notify/worker.py:146-158`) and links and devices stay. Send-time cancel is REQ-NOTIF-DELIV-11. |
| REQ-NOTIF-SEC-4 | The Web Push Topic is a hash of the dedupe key, so push services never see tickers or strategy ids in it. | must | existing | `notify/events.py:304-311`; `test_notify_events.py::test_push_topic_is_short_urlsafe_and_opaque` |
| REQ-NOTIF-SEC-5 | Deleting a user deletes their deliveries, preferences, push devices, Telegram link, price alerts and screen alerts and keeps their feed only anonymised for the audit trail, and a person can export their own notification history as CSV or JSON. | should | existing: `src/stonks/accounts/erasure.py` keeps the feed under the pseudonymous id and deletes deliveries, prefs, devices, links and alerts; `src/stonks/accounts/data_export.py` exports the feed as JSON; `tests/integration/signup/test_quotas_and_account.py` | (critic) User foreign keys cascade on several tables (outbox `migrations_sqlite/051_smaller_comforts.sql:66`, prefs `:128`, screen alerts `:161`); the feed table `alerts.user_id` (`:43`) does not cascade and no export exists. Source: GDPR Art. 17 and 20 (EU owner) https://gdpr-info.eu/art-17-gdpr/; Owner NOTIF9, ACCT5 (2026-12-06) |
| REQ-NOTIF-SEC-6 | The push tag (`tag` in the payload) is opaque like the Topic, never a raw dedupe key. | must | existing | (critic) `notify/webpush.py:114` uses `message.topic` (hashed, REQ-NOTIF-SEC-4) or the numeric id. |

## Conflicts resolved

- Payload minimal vs Telegram commands and briefings: `notify/events.py` keeps amounts out of push, mail and webhook, but /positions, /today and briefings send amounts. Resolved: command replies are answers the person asked for in their own chat, so they may hold amounts with a one-time privacy notice (REQ-NOTIF-TG-10). Pushed briefings must not (REQ-NOTIF-BRIEF-5).
- Viewer access: the design role table blocks viewers from notification settings, but viewers get feed rows and may send a test. The owner confirmed viewers manage their own channels (NOTIF1, REQ-NOTIF-ROLE-2). The console Mark read mismatch is a plain bug and stays must (REQ-NOTIF-FEED-5).
- TTL vs fallback channels: TTL exists only for push. Resolved by applying the category TTL to every channel at send time (REQ-NOTIF-DELIV-7), so a fallback email never brings a 12 h old signal.
- Briefing category: a new category would change the closed `Category` set and the preferences table. Resolved as should, with a topic switch allowed as the cheaper route (REQ-NOTIF-ROUTE-14).
- P49 ("never crash, never stall") is in `docs/principles.md` (PR #101) and is applied here as a cross-cutting bar.
- Web research on EU iOS Home Screen web apps found a 2024 article saying Apple removed them in the EU in iOS 17.4. Apple reversed that before release, so REQ-NOTIF-PUSH-7 stays as is; to confirm on a current EU iPhone.

## Critic changes

- Status corrected: REQ-NOTIF-TRADE-7 raised from should to must, since it is the payload privacy rule of `notify/events.py:1-7` and REQ-NOTIF-BRIEF-5 is already must for the same rule.
- Wrong row count in the draft summary: it said 138 rows; the draft held 125. This file now holds 161 (36 added by the critic).
- Duplicates kept on purpose and cross-referenced: the PAPER or LIVE label appears in ROUTE-11 (all channels), FEED-7 (console), TG-8 (bot replies) and BRIEF-7 (briefings). Test them as one feature with four surfaces.
- Not one testable sentence: REQ-NOTIF-TRADE-5 bundles seven producers. Kept, but its test must cover each producer; REQ-NOTIF-ROUTE-16 makes that list checkable.
- Status note: REQ-NOTIF-TG-9 is labelled partial, but the time zone part is not built at all; read it as new for the time zone.
- Real bugs found, not only gaps: same-day dedupe drops a second rejection or approval batch (ROUTE-15); queued rows ignore later mutes, unlinks and disabled users (DELIV-11); live broker rejections are normal urgency and wait out quiet hours (TRADE-10).
- Areas the draft did not cover, now added: send-time cancellation, latency and benchmark numbers (DELIV-12, FEED-12, PRICE-16), recovery after outage or restore (DELIV-13), per-person delivery history (DELIV-14), first-time and no-channel states (PREF-13, PREF-14, FEED-10), phone and screen reader rows for the settings grid and bell (PREF-15, FEED-13), push blocked and VAPID rotation (PUSH-12, PUSH-13), bot token failure (TG-14), halt clear and resume (TRADE-9), lake coverage and currency for price alerts (PRICE-14, PRICE-15), owner told of failing screens and briefings (SCREEN-9, BRIEF-8, BRIEF-9), admin cannot read others (ROLE-5), erasure and export (SEC-5).

## Interactions with other areas

- PROD (tick, halts, live stages): producers of TRADE rows; ROUTE-15 and TRADE-10 change their dedupe keys and urgency.
- ACCT (users, roles, portfolios): disabling or deleting a user drives DELIV-11, ROLE-6 and SEC-5; the portfolio mode drives the PAPER or LIVE label.
- OPS (health, backup, scheduler): OPS-2, OPS-3, OPS-6 and DELIV-13 read the outbox; restore must not resend stale rows.
- DATA (lake, calendars, universes): PRICE-14 depends on `universe ensure`; EVENT rows depend on the calendars refresh.
- CHAT (assistant): briefings run the assistant (BRIEF-8, BRIEF-9); the assistant's MCP tools can manage price alerts (`mcp/tools/price_alerts.py`), so CHAT must say whether that needs the person's confirmation.

## Out of scope

- Native mobile apps and APNs or FCM direct sends (the PWA and Web Push cover phones).
- SMS and voice calls.
- Group or channel Telegram chats and a public bot webhook (long polling only, private chats only).
- Any notification action that places, changes or approves an order (approvals stay in the web app with its checks).
- Marketing or engagement notifications.
- The assistant chat itself (covered by the CHAT requirements).


## Research sources

- Telegram Bot FAQ, limits of about 1 message per second per chat and 30 per second in bulk: https://core.telegram.org/bots/faq
- grammY flood limits guide: https://grammy.dev/advanced/flood
- Telegram FAQ, secret chats and cloud chats: https://telegram.org/faq
- Telegram bot inline keyboards: https://core.telegram.org/bots/features#inline-keyboards
- MDN, Push API best practices: https://developer.mozilla.org/docs/Web/API/Push_API/Best_Practices
- Apple, web push in web apps and browsers: https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers
- RFC 8030, Web Push (TTL, Urgency, Topic): https://www.rfc-editor.org/rfc/rfc8030
- RFC 8058, one-click unsubscribe: https://www.rfc-editor.org/rfc/rfc8058
- NN/g, mistakes in mobile push notifications: https://www.nngroup.com/articles/push-notification/
- AHRQ PSNet, alert fatigue primer: https://psnet.ahrq.gov/primer/alert-fatigue
- JAMIA, alert fatigue and override measurement: https://academic.oup.com/jamia/article/25/5/476/4569609
- Repeated alerts and alert fatigue (PMC5387195): https://pmc.ncbi.nlm.nih.gov/articles/PMC5387195/
- TradingView, alert frequencies: https://www.tradingview.com/support/solutions/43000474415
- GitHub, validating webhook deliveries: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
- WCAG 2.2 SC 4.1.3 status messages: https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html
- WCAG 2.2 Understanding docs (1.4.1 use of colour, 4.1.2 name, role, value): https://www.w3.org/WAI/WCAG22/Understanding/
- RFC 8292, VAPID: https://www.rfc-editor.org/rfc/rfc8292
- GDPR Art. 17 (erasure): https://gdpr-info.eu/art-17-gdpr/
