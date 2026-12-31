# Threat model

What could go wrong if someone attacks Stonks, what stops them today, and what does not. [security.md](security.md) describes the controls one by one. This page starts from the attacker instead, so a missing control shows.

It covers a home install: one PC that serves a family over Tailscale, with open sign-up for anyone who reaches it. It is our own review, not an outside audit. If something happened already, go to [the security incident runbook](runbooks/security-incident.md).

Last review: 2026-12-14.

## At a glance

`tested` means a control with a named test stops that harm. `gap` means something is missing and is listed under [Open gaps](#open-gaps). `-` means the threat does not reach it.

<!-- threat-coverage:start -->
| Threat | Order | Limit | Secret | Data |
|---|---|---|---|---|
| T1. Stolen unlocked phone | tested, gap | tested, gap | tested, gap | tested |
| T2. Stolen PC | gap | - | gap | gap |
| T3. Malware on the PC | gap | gap | gap | gap |
| T4. Leaked API token | tested | tested | tested | tested |
| T5. Taken-over family account | tested | tested | - | tested |
| T6. Hostile registered person | tested | tested | tested | tested |
| T7. Another device on the tailnet | tested | - | tested | tested |
| T8. Stolen backup | - | - | tested | tested, gap |
| T9. Hostile dependency | tested, gap | tested, gap | tested, gap | tested, gap |
| T10. Taken-over GitHub account | gap | gap | gap | gap |
| T11. False vendor data | tested, gap | - | - | - |
| T12. Hostile text reaching the assistant | tested | tested | tested | tested |
| T13. Taken-over mailbox | tested | - | - | tested |
<!-- threat-coverage:end -->

Three threats have no tested control at all: a stolen PC, malware on the PC and a taken-over GitHub account. All three end with someone else's code or hands on the machine, and Stonks cannot defend itself from there.

## What is protected

| Harm | What it means |
|---|---|
| order | Someone places, changes or approves an order with real money |
| limit | Someone loosens a risk limit or turns trading back on |
| secret | Someone learns a password, a broker key, the data key, a token or the master key |
| data | Someone reads or changes a person's holdings, orders, chats or account |

## Who might attack

| Who | What they start with |
|---|---|
| A thief | A phone or the PC, perhaps unlocked |
| Someone who tricked a person | A password, a code, a mailbox or a token |
| A person with an account | Their own sign-in, because anyone who reaches Stonks can register |
| A device on the tailnet | A network path to the sign-in page |
| Someone upstream | A package, the GitHub account, a data vendor, or a text the assistant reads |

## Where trust changes hands

```mermaid
flowchart LR
  P[Phone or browser] -- "1: sign-in and code" --> A
  T[Script or MCP] -- "2: API token" --> A
  TG[Telegram chat] -- "3: linked chat" --> A
  V[Data vendors] -- "4: prices and texts" --> A
  G[GitHub main] -- "5: auto-deploy" --> PC
  subgraph PC[Home PC]
    A[Stonks app] --> D[(Databases and .env)]
    A --> S[Code sandbox]
  end
  A -- "6: orders" --> B[Broker]
  A -- "7: encrypted copies" --> K[(Backup bucket)]
  A -- "8: prompts" --> M[Model server]
```

| Line | What is checked there |
|---|---|
| 1 | Password, second factor, and a fresh code for anything that moves real money |
| 2 | The token's scopes and its owner's role, never a fresh code |
| 3 | A one-time link code, then the role of the linked person |
| 4 | Quality checks, a second price source and the price band |
| 5 | Only `main`, only with green checks. Nothing checks who merged |
| 6 | Risk rules, caps, halts and stage gates |
| 7 | Encrypted before it leaves the PC |
| 8 | Answers are untrusted. Code decides what a tool may do |

Inside the PC there is no line. Whoever can run a program as the app's Windows user is trusted like the app.

## Threats

### T1. Stolen unlocked phone

**Could reach:** order, limit, secret, data

The thief has an open Stonks session, and often the mailbox, the Telegram chat and the code app too.

| Control | Stops | Test |
|---|---|---|
| A real-money order needs a code checked in the last 10 minutes | order | `tests/integration/app/multiuser/test_manual_orders_api.py::test_real_money_needs_a_fresh_second_factor` |
| So does approving order tickets | order | `tests/integration/app/multiuser/test_tickets_api.py::test_approving_needs_a_fresh_second_factor` |
| So does a new real-money plan, and any change that puts more money at stake | order | `tests/unit/test_plan_changes.py::test_a_new_real_money_plan_needs_one`, `tests/unit/test_plan_changes.py::test_more_at_stake_needs_a_fresh_second_factor` |
| So does starting an options strategy with real money | order | `tests/integration/app/multiuser/test_option_strategies_api.py::test_the_trader_alone_starts_it_with_real_money` |
| Making a record public needs the owner in a browser, not a token | data | `tests/integration/app/multiuser/test_records_api.py::test_nobody_but_the_owner_in_a_browser_publishes` |
| No Telegram button trades | order | `tests/integration/app/multiuser/test_telegram.py::test_no_other_button_does_anything` |
| System limits need an admin and a fresh code | limit | `tests/integration/app/multiuser/test_system_settings_api.py::test_a_change_needs_a_fresh_second_factor` |
| A person's own limits can only be stricter than the system's | limit | `tests/integration/app/multiuser/test_trader_ux_api.py::test_a_looser_limit_is_listed_as_ignored` |
| A token that trades needs a fresh code to make | secret | `tests/integration/auth/test_auth_service.py::test_token_rules` |
| A broker key is never shown again after it is saved | secret | `tests/integration/app/test_api_connections.py::test_connect_with_keys_never_echoes_or_logs_the_secret` |
| An exchange key that can withdraw money is refused and not stored | secret | `tests/integration/connections/test_kraken_service.py::test_a_key_that_can_withdraw_is_refused_and_not_stored` |
| Sessions end after 12 idle hours and after 7 days | data | `tests/integration/auth/test_auth_service.py::test_session_idle_and_absolute_timeouts` |
| Any other device can sign the phone out | data | `tests/integration/app/test_api_account_security.py::test_session_list_and_sign_out_everywhere` |

**Risk left:** Until the session ends, the thief reads everything the person can read, places paper orders, and can put the person's own limits back to the system's. A real-money plan that already runs keeps buying on its dates, and the thief can pause or end it. The fresh code is only as good as the lock on the code app (G1).

### T2. Stolen PC

**Could reach:** order, secret, data

The disk holds the databases, the local backups and `.env` with the master key, so stored broker keys can be opened. Nothing in Stonks helps once the disk can be read (G2). The Health page tells the admins whether the disks that hold the data are encrypted (`disk_encryption`, `tests/unit/test_disk_encryption.py`). It informs and stops nothing, so it does not count as a control here. What helps is outside: the Windows password, disk encryption, and changing every key quickly.

**Risk left:** Everything on the disk counts as known to the thief unless the disk is encrypted. The encrypted copies in the bucket bring the service back on another machine.

### T3. Malware on the PC

**Could reach:** order, limit, secret, data

A program that runs as the app's Windows user reads `.env` and the databases, types the same shell commands as the owner, and can change the app itself. The typed phrase for a live order in the shell stops a slip of the hand, not a program. The broker's own limits are the only ones out of its reach (G3).

**Risk left:** Full control until the malware is found.

### T4. Leaked API token

**Could reach:** order, limit, secret, data

A personal token (`stk_...`) ends up in a log, a chat or a stolen laptop.

| Control | Stops | Test |
|---|---|---|
| A token never counts as a fresh code, so it cannot place or approve real-money orders | order | `tests/unit/test_auth_primitives.py::test_tokens_can_never_do_step_up_or_session_only_actions` |
| The same holds over the API for order drafts | order | `tests/integration/app/multiuser/test_order_drafts_api.py::test_a_draft_is_priced_and_approved_only_with_a_fresh_second_factor` |
| On a real-money plan a token only leaves a draft | order | `tests/integration/app/multiuser/test_plans_api.py::test_a_token_only_drafts_a_change_to_a_real_money_plan` |
| A token cannot change system limits | limit | `tests/integration/app/multiuser/test_system_settings_api.py::test_a_change_needs_a_fresh_second_factor` |
| A token cannot make another token | secret | `tests/integration/auth/test_auth_service.py::test_token_rules` |
| No setting the API shows holds a secret | secret | `tests/integration/app/multiuser/test_system_settings_api.py::test_secrets_and_unknown_keys_are_not_editable` |
| A token reaches only its scopes | data | `tests/integration/app/test_api_permissions.py::test_lab_only_token_cannot_trade_or_run_ticks` |
| A revoked token stops at once | data | `tests/integration/auth/test_auth_service.py::test_token_lifecycle` |
| Its last uses show an address you do not know | data | `tests/integration/auth/test_auth_hardening.py::test_the_last_uses_of_a_token_are_kept_and_capped` |

**Risk left:** Until it is revoked, the token reads its owner's books. With `trade` it places paper orders, cancels orders and puts its owner's own limits back to the system's. With `admin` it can start a trading run or a restart, though not choose the orders. The old shared `STONKS_API_TOKEN` acts as an admin until the next release refuses it.

### T5. Taken-over family account

**Could reach:** order, limit, data

Someone has a family member's password, and may trick them into giving a code.

| Control | Stops | Test |
|---|---|---|
| The password alone opens nothing | order, data | `tests/integration/auth/test_auth_service.py::test_later_login_verifies_totp_and_rejects_replay` |
| Wrong codes lock the account's codes | order, data | `tests/integration/auth/test_auth_hardening.py::test_the_hundredth_wrong_code_in_a_row_locks_codes_until_an_admin_resets` |
| Live caps bound every order and every day | order | `tests/unit/test_live_safeguards.py::test_per_order_and_per_day_caps_clip_opening_orders` |
| A trader cannot touch system limits | limit | `tests/integration/app/test_api_permissions.py::test_traders_cannot_call_admin_routes` |
| A sign-in from a new device tells the person | data | `tests/integration/auth/test_security_notices.py::test_same_device_is_quiet_and_a_new_device_is_told` |
| One account never opens another person's book | data | `tests/integration/app/test_api_auth.py::test_no_get_route_shows_another_users_data` |

**Risk left:** A code read out to a trickster works for that minute and then counts as fresh for 10 minutes. In that time real orders are possible on this person's books, inside the caps. An admin's account reaches the system limits the same way. A passkey cannot be read out, but the code stays as a second way in.

### T6. Hostile registered person

**Could reach:** order, limit, secret, data

Anyone who reaches Stonks can register, and a new account is a trader with paper money.

| Control | Stops | Test |
|---|---|---|
| Nobody approves another person's ticket | order | `tests/integration/app/multiuser/test_tickets_api.py::test_nobody_approves_another_persons_ticket` |
| Other people's orders read as missing | order | `tests/integration/app/multiuser/test_manual_orders_api.py::test_another_owners_orders_read_as_missing_everywhere` |
| Approving your own strategy starts nobody else's trading | order | `tests/integration/app/multiuser/test_approve_alone_api.py::test_a_trader_approves_with_an_override_and_nobody_else_is_touched` |
| Another person's plan and intraday set-up read as missing | order, data | `tests/integration/app/multiuser/test_plans_api.py::test_another_persons_plan_is_missing_on_every_route`, `tests/integration/app/multiuser/test_intraday_setup_api.py::test_another_person_s_portfolio_reads_as_missing` |
| Trading during the day can be set up on paper portfolios only | order | `tests/integration/app/multiuser/test_intraday_setup_api.py::test_only_a_paper_portfolio_can_trade_during_the_day` |
| Paper futures stay on simulated portfolios, and another person's book reads as missing | order, data | `tests/integration/app/multiuser/test_futures_api.py::test_refusals`, `tests/integration/app/multiuser/test_futures_api.py::test_books_are_private_and_the_data_is_the_operators` |
| A public record names no person, amount, ticker or strategy, and opens nothing in Stonks | data | `tests/unit/test_records_publish.py::test_no_file_holds_anything_private`, `tests/integration/app/multiuser/test_records_api.py::test_a_public_record_opens_nothing_in_stonks` |
| Traders cannot call admin routes | limit | `tests/integration/app/test_api_permissions.py::test_traders_cannot_call_admin_routes` |
| A code strategy sees no secrets | secret | `tests/integration/test_sandbox_escapes.py::test_no_secrets_in_the_environment` |
| It reads no files of the server or of other people | secret, data | `tests/integration/test_sandbox_escapes.py::test_no_reads_of_server_or_other_users_data` |
| It has no network | data | `tests/integration/test_sandbox_escapes.py::test_no_network` |
| On Linux the kernel refuses the same without the audit hook | secret, data | `tests/integration/test_sandbox_kernel.py::test_the_kernel_keeps_the_worker_in_its_own_folder`, `tests/integration/test_sandbox_kernel.py::test_the_kernel_refuses_the_network_processes_and_other_programs` |
| A stranger gets nothing of another person from any route | data | `tests/integration/app/multiuser/test_two_strangers.py::test_a_stranger_gets_nothing_of_hers_from_any_route` |

**Risk left:** A person may share a bad strategy, and may later swap in a new model version of it. Followers who trade it with real money are protected by their own choice, the author's name on it and the caps. The sandbox is strong but is not a separate machine.

The answer that a deposit on a broker statement is not a portfolio's money (`POST /api/records/{id}/broker-months/not-mine`) needs the right to trade, but it places no order and changes no threat. Only the owner of the record gives it, and it is kept for good.

### T7. Another device on the tailnet

**Could reach:** order, secret, data

A family tablet, a guest's laptop or a shared machine can open the Stonks address.

| Control | Stops | Test |
|---|---|---|
| Every write needs a credential | order | `tests/integration/app/test_api_permissions.py::test_every_other_write_is_refused_without_a_credential` |
| Portfolio reads need one too, even from the PC itself | data | `tests/integration/app/test_api_portfolio_scope.py::test_portfolio_reads_need_a_credential_even_on_loopback` |
| Open reads are off in every shipped setting | data | `tests/unit/test_open_reads_off_on_servers.py::test_no_deploy_file_turns_on_the_dev_profile` |
| Password guesses are limited per address | secret | `tests/integration/auth/test_auth_service.py::test_login_rate_limit_per_ip` |
| Containers publish their ports on the PC only | order, secret, data | `tests/unit/test_deploy_pc_compose.py::test_every_published_port_on_the_pc_binds_loopback_only` |
| The remote MCP server answers only the tailnet, and only after sign-in | data | `tests/unit/test_mcp_remote.py::test_mcp_without_a_token_is_401_with_resource_metadata` |

**Risk left:** The device sees the sign-in page, the API description and the file that says where to report a vulnerability (`/.well-known/security.txt`, which holds only the contact address an admin set), and can register an account (T6). Which devices may reach the PC is set in Tailscale, and Stonks does not check it.

### T8. Stolen backup

**Could reach:** secret, data

Someone gets into the bucket, or takes a disk with backups.

| Control | Stops | Test |
|---|---|---|
| A copy from the bucket does not open without the backup key | secret, data | `tests/integration/test_ops_offsite.py::test_object_without_the_key_cannot_be_opened` |
| A changed copy is refused | data | `tests/unit/test_security_file_crypto.py::test_tampered_chunk_fails` |
| Broker keys inside any backup are sealed | secret | `tests/integration/connections/test_service.py::test_no_secret_reaches_the_database_in_clear` |
| Every sealed column is on one list, so a key change misses none | secret | `tests/integration/auth/test_secret_rewrap.py::test_every_sealed_column_is_registered` |

**Risk left:** The backup folder on the PC is not encrypted. It holds names, emails, orders and password hashes in the clear (G4). The bucket's files show their date and size.

### T9. Hostile dependency

**Could reach:** order, limit, secret, data

A library that Stonks uses ships a version with hostile code. It would run with the app's rights.

| Control | Stops | Test |
|---|---|---|
| Every pull request with code fails on a known bad version | order, limit, secret, data | `tests/unit/test_workflows.py::test_every_pull_request_with_code_runs_the_three_security_gates` |
| An accepted finding ends on its date | order, limit, secret, data | `tests/unit/test_audit_allowlist.py::test_an_expired_entry_stops_counting` |
| Build steps from others are pinned to one commit | secret | `tests/unit/test_workflows.py::test_every_action_is_pinned_to_a_commit` |
| Container images from others are pinned by digest | secret | `tests/unit/test_deploy_pc_compose.py::test_third_party_images_are_pinned_by_tag_and_digest` |
| The library that talks to crypto exchanges stays at one release | order, secret | `tests/unit/test_crypto_library.py::test_the_version_is_pinned_to_one_release` |
| The console talks to its own address only | secret, data | `tests/unit/test_api_csp.py::test_the_console_policy_allows_only_this_origin` |

**Risk left:** These stop versions someone already reported. A fresh hostile version that nobody reported yet passes all of them (G5). The lock files keep it out until an update is merged.

### T10. Taken-over GitHub account

**Could reach:** order, limit, secret, data

The PC installs every green commit on `main` by itself. Whoever holds the owner's GitHub account can merge code without a second person, change the checks, and have it running on the PC within minutes (G6).

These help against less than a full takeover. The deployer takes only `main`, and only with the three required checks green (`tests/unit/autodeploy/test_agent.py::test_waits_for_every_required_check_on_main`). Workflows start with a read-only token (`tests/unit/test_workflows.py::test_every_workflow_starts_from_a_read_only_token`). An admin can pause updates, and the pause holds (`tests/unit/autodeploy/test_agent.py::test_pause_stops_deploys_but_not_detection`).

**Risk left:** The PC is as safe as the GitHub account. The account's own sign-in is outside Stonks, and nothing here checks it.

### T11. False vendor data

**Could reach:** order

A wrong or planted price makes a strategy buy or sell the wrong thing, or the wrong amount.

| Control | Stops | Test |
|---|---|---|
| Impossible bars go to quarantine | order | `tests/integration/test_ingest_quality_pipeline.py::test_bad_rows_go_to_quarantine_not_bars` |
| A fetched minute that makes no sense is left out when a gap in the live prices is filled | order | `tests/unit/streaming/test_eodhd_history.py::test_a_row_that_is_no_sound_minute_is_left_out` |
| Real money goes only through a broker adapter that passed the shared checks | order | `tests/unit/test_broker_conformance_record.py::test_real_money_is_refused_through_an_adapter_that_has_not_passed` |
| With the second price source on, a close far from it holds that ticker | order | `tests/unit/test_price_check.py::test_a_large_close_gap_holds_that_ticker` |
| With it on, trading halts when many tickers differ | order | `tests/unit/test_price_check.py::test_a_systematic_gap_opens_the_operational_halt_until_a_clean_check` |
| A live order far from the broker's price is dropped | order | `tests/unit/test_live_safeguards.py::test_a_gap_since_the_decision_drops_an_opening_order_only` |
| Live caps bound every order and every day | order | `tests/unit/test_live_safeguards.py::test_per_order_and_per_day_caps_clip_opening_orders` |
| The first ten real orders at an exchange with no test account stay at the smallest size | order | `tests/integration/connections/test_exchange_practice.py::test_the_first_ten_real_orders_stay_at_the_smallest_size` |
| At the practice stage no order reaches the exchange | order | `tests/integration/connections/test_exchange_practice.py::test_the_real_broker_is_shut_at_the_practice_stage` |

The European filings index (`stonks ingest europe`) is one more outside source of company figures. Its text is read as numbers only, a report it garbles is skipped (`tests/unit/test_european_filings.py::test_a_malformed_report_is_skipped_like_a_broken_one`), and no factor, screen or order uses the figures yet. A compared paid source adds only a record file, and none is in use.

The shared reader for paged vendor lists (`ingest/sources/paging.py`) adds no outside source and changes no threat. A list that repeats a page or never ends stops with an error (`tests/unit/test_vendor_paging.py::test_a_list_that_repeats_its_page_is_an_error_not_an_endless_read`).

A crypto exchange is one more place an order can go. Stonks calls only the endpoints on its own list, and none of them moves money out or borrows (`tests/unit/test_crypto_library.py::test_an_endpoint_outside_the_list_is_never_called`, `tests/unit/test_crypto_profiles.py::test_no_exchange_lists_an_endpoint_that_moves_money_or_borrows`). A key that gains the right to withdraw later stops every new order (`tests/integration/connections/test_kraken_service.py::test_a_key_that_gained_withdrawal_stops_every_new_order`). The public register of crypto firms can only stop buys, never allow more (`tests/integration/connections/test_kraken_service.py::test_an_exchange_that_left_the_register_takes_no_buys`).

When Interactive Brokers shows no exchange rate, the stored rate sizes the currency conversion before a buy. It must be at most one trading day old, and with no such rate the buy is refused (`tests/unit/test_ibkr_factory.py::test_an_old_stored_rate_or_no_lake_refuses_the_buy`). A wrong stored rate can make a conversion too large or too small, and the money stays in the account. The eToro trading rules (`execution/brokers/etoro/rules.py`) are only read there, so they add no way to place an order.

**Risk left:** The second price source is off until an admin turns it on (G7), and a small error that both sources share passes. Company figures and news have no second source, so a strategy built on them can be misled inside the caps. The minutes that fill a gap come from the vendor of the live prices, so they are no second opinion.

### T12. Hostile text reaching the assistant

**Could reach:** order, limit, secret, data

A news text, a company description or an uploaded file tells the assistant to do something.

| Control | Stops | Test |
|---|---|---|
| The assistant has no tool that places an order | order | `tests/unit/assistant/test_safety.py::test_the_default_set_is_small_and_never_holds_direct_orders` |
| It drafts only inside its caps and can never approve | order | `tests/integration/app/multiuser/test_order_drafts_api.py::test_the_assistant_drafts_only_inside_its_envelope` |
| Changing a draft or an alert, or stopping a job, waits for the person's yes | data | `tests/unit/assistant/test_safety.py::test_these_writes_never_run_without_asking` |
| An action that needs a fresh code is refused | limit, secret | `tests/integration/app/multiuser/test_mcp_permissions.py::test_step_up_actions_are_refused_with_a_pointer_to_the_web_app` |
| What a tool returns reaches the model marked as untrusted | order, data | `tests/unit/assistant/test_safety.py::test_tool_results_reach_the_model_as_untrusted_data` |
| A text cannot close its own untrusted block | order, data | `tests/unit/assistant/test_safety.py::test_a_tool_result_cannot_close_its_untrusted_block` |
| Its tools see only the person's own rows | data | `tests/integration/app/multiuser/test_mcp_isolation.py::test_mcp_tools_never_show_or_change_another_users_rows` |
| The chat page loads nothing from other addresses | data | `tests/unit/test_api_csp.py::test_the_console_policy_allows_only_this_origin` |

**Risk left:** A hostile text can still make an answer wrong or put a bad link in it. The person has to read a draft before approving it.

### T13. Taken-over mailbox

**Could reach:** order, data

Password reset links go to the mailbox.

| Control | Stops | Test |
|---|---|---|
| A reset asks for the second factor too | order, data | `tests/integration/signup/test_account_recovery.py::test_a_reset_needs_the_second_factor_when_one_is_set_up` |
| Asking to drop a lost second factor waits 72 hours and tells every channel | order, data | `tests/integration/signup/test_account_recovery.py::test_lost_factor_reset_waits_and_tells_every_channel` |
| Any signed-in device can cancel that request | order, data | `tests/integration/signup/test_account_recovery.py::test_a_signed_in_session_cancels_the_reset` |

**Risk left:** If nobody reacts for 72 hours, whoever holds the mailbox gets the account.

## Open gaps

Only the owner accepts a risk. None is accepted yet. An accepted row says `accepted by the owner on DATE, review by DATE: reason`, and counts as open again after its review date.

| Gap | Threats | Harm | What is missing | What would close it | State |
|---|---|---|---|---|---|
| G1 | T1 | order, limit, secret | The code app often sits on the same phone as the console. Stonks cannot tell, and a passkey prompt asks for a fingerprint or face but does not insist on it | Lock the code app with a fingerprint, and make Stonks insist on it for passkeys | open |
| G2 | T2 | order, secret, data | The master key sits on the same disk as what it seals, so both rest on the disk's own encryption. Stonks shows its state to the admins and cannot turn it on | Disk encryption on, with the `disk_encryption` check on the Health page in order | open |
| G3 | T3 | order, limit, secret, data | A program running as the app's Windows user can do all the app can | Set order limits at the broker itself, and run the app as its own Windows user or in its container with secret files | open |
| G4 | T8 | data | Backups on the PC are not encrypted | Encrypt the backup folder's disk, or seal local backups as the bucket copies are | open |
| G5 | T9 | order, limit, secret, data | A hostile version nobody reported yet is not caught | Wait some days before taking a new version, unless it fixes a security hole | open |
| G6 | T10 | order, limit, secret, data | The deployer trusts `main` whoever merged it | A passkey on the GitHub account, and a deployer that installs only commits signed with a key kept off GitHub, or asks for a tap first | open |
| G7 | T11 | order | The second price source (`[production.price_check]`) is off in the shipped settings | Turn it on, and say on the Health page while it is off | open |

## Keeping it current

- `uv run python -m tools.threat_check` fails when a control names a test that is gone, or when a harm has neither a tested control nor a listed gap. CI runs it.
- After changing a section, run it with `--write` to refresh the table at the top.
- `--strict` also fails while a harm has only an open gap. It does not pass today.
- A pull request that adds an open route, an outside data source, a secret or a way to place an order changes this page in the same pull request. `--changed origin/main` fails when it does not, and CI runs it on each pull request. If the change does not alter any threat, say so in a line under the threat it is closest to.
- Read the whole page again once a year, and before the first portfolio moves to a real-money stage, then set "Last review" at the top. The check fails when the last review is more than a year old.
