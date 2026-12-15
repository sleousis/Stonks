# People portal

Admins open People in the console to see who needs help and why. The list says for each person whether something needs attention. A person's page (`/admin/users/<id>`) opens with every problem in a plain sentence, and the fix sits next to it. It works on a phone.

```mermaid
flowchart LR
  A[People list] -->|needs attention| B[Person's page]
  B --> C[Health checks]
  C --> D[Plain sentence and fix]
  D -->|admin acts| E[Audit row and a notice to the person]
  B -->|each opening| F[Audit row]
```

## What the checks look for

Problems that block sign-in come first.

| Problem | Fix on the page |
| --- | --- |
| The account is disabled | Enable |
| The account waits for an admin | Approve |
| The email is not confirmed | Send the email again (or set up email on the server first) |
| Locked out after failed sign-ins | Unlock |
| An address they use is locked, maybe by someone else on the same network | Unlock |
| Codes turned off after 100 wrong ones in a row | Reset the authenticator app |
| No authenticator app | The person sets it up at their next sign-in |
| The current terms are not accepted | Only the person can accept them |
| Notifications do not arrive | Send a test |
| A broker sign-in expired or updates keep failing | The person connects the broker again |
| Their jobs failed lately | Read the reason in the list |
| A daily limit was reached | It starts again at midnight UTC |

A person with no phone, browser or chat set up gets a note. Notes do not count as needing attention.

A check that cannot run never breaks the page. The other checks still show, and the page says that some could not run.

Below the problems are the last sign-ins with their devices, failed jobs with the plain reason, the state of each notification channel and the state of each broker connection.

## What an admin can do

| Action | Fresh code | The person gets a notice |
| --- | --- | --- |
| Change the role, disable or enable | yes | yes |
| Reset the password or the authenticator app | yes | yes |
| Sign out everywhere (browsers, API tokens go on) | yes | yes |
| Unlock the sign-in after failed tries | yes | yes |
| Approve a new account | as in New sign-ups | as in New sign-ups |
| Send the confirmation email again | no | the email itself |
| Send a test notification | no | the test itself |
| Make a viewer who asked a trader | yes | yes |
| Decline a request for trader access, with a reason | no | yes |

Every action is written to the audit log. An unlock keeps the failed tries on record. When other people's failed tries lock a shared address, the unlock opens that address for everyone there, and their own accounts stay as locked as they were. The notice about a disabled account goes out to the devices and chats the person has, and it waits in their feed until the account is enabled again. Admins change their own sign-in in Profile, not here. A new confirmation email counts toward the same limits as the person's own requests.

## Requests for trader access

A viewer can press "Request trader access" next to anything only a trader may do, or in their profile. Every admin gets a notification, and the request waits on top of People until it is answered or the person's role changes. The answer shows in the person's profile, and they also get a notification. A person can ask once a week. Asking again while a request waits sends the same request again, it never makes a second one.

## What it never shows

Admins see totals only. The portal never shows a person's positions, orders, profit and loss, balances, broker account numbers, chats or secrets. It also leaves out IP addresses, session ids, the name a person gave a connection, raw errors and job settings. There is no way to sign in as someone else, and nothing about real money: that is each trader's own business.

Each opening of a person's page writes a `people.opened` audit row with the admin and the person. Each read of the list writes an `admin.read.users` and an `admin.read.attention` row. Each read of the waiting requests writes an `admin.read.access_requests` row.

## Settings

`[accounts.people]` in `config/default.toml`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `window_days` | 7 | How far back failed jobs, tries and notifications count |
| `rows` | 10 | Sign-ins and failed jobs a page lists |
| `sync_failures` | 3 | Failed broker updates in a row before it is a problem |

## Add a check

Add one module in `src/stonks/people/checks/` with a `PersonCheck` subclass that names its `Problem` texts. It is found by itself. Every sentence needs its Greek text in `web/src/app/core/i18n/el.json`, and a unit test fails without it. A check reads facts about the account, never holdings.

The API is `GET /api/people`, `GET /api/people/{id}` and one `POST` per action (see [api/rest.md](api/rest.md)). Permissions are in [security.md](security.md).
