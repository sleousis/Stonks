# Your webhook: the request body

Stonks can send your alerts to a web address you own (Alert settings, More channels). Each alert is one `POST` with a JSON body. This page is the contract for that body (REQ-NOTIF-MAIL-6). The fields describe Stonks alerts, not any vendor's format.

## Version 1

```json
{
  "schema": "stonks.notification",
  "schema_version": 1,
  "category": "order",
  "level": "warning",
  "title": "Order rejected",
  "body": "1 order rejected",
  "deep_link": "/orders",
  "message": "1 order rejected",
  "fields": {"category": "order", "deep_link": "/orders"},
  "text": "[WARNING] Order rejected: 1 order rejected"
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | Always `stonks.notification`. |
| `schema_version` | integer | `1`. Read it first and ignore versions you do not know. |
| `category` | string | What the alert is about: `signal`, `order`, `risk`, `system`, `price_alert`, `event_alert`, `screen_alert`, `briefing`, `fill` or `deploy`. New categories may be added within a version. |
| `level` | string | `info`, `warning` or `error`. |
| `title` | string | One short line, at most 80 characters. |
| `body` | string | One line, at most 240 characters. No amounts or holdings unless you asked for them elsewhere. |
| `deep_link` | string or null | A path in the console, such as `/orders`. Put your console's address in front of it. |
| `message` | string | The same as `body`, under the name the first webhooks used. |
| `fields` | object | `category` and `deep_link` again, under the names the first webhooks used. |
| `text` | string | One line for chat tools that only show a `text` field. |

## How versions change

- Adding a field, or a new value of `category`, keeps version 1. Ignore fields you do not know.
- Removing or renaming a field, or changing what one means, makes version 2. That change is listed in the release notes.

## Signed requests

When your webhook has a signing secret, each request carries `X-Stonks-Signature-256: sha256=<hex>`. Check it on the raw body before you parse the JSON. See [Signed webhooks](operations.md#signed-webhooks).

## Delivery

- Stonks never follows a redirect and only sends to public addresses.
- A `2xx` answer means delivered. A `429` or `5xx` answer is tried again later. Any other answer gives up on that alert.
