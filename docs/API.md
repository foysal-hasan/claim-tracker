# API of Claim tracker

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Claim tracker

| Route | What it does |
|---|---|
| `GET /api/v1/claim-tracker/example` | An invented debate, to try the product with. |
| `POST /api/v1/claim-tracker/documents` | Finds and matches the claims in the background. Read the text until its status is not `working`. |
| `GET /api/v1/claim-tracker/documents` | Newest first, without their results. |
| `GET /api/v1/claim-tracker/documents/{document_id}` | The claims of a text, with the checked claims that match, as they were on the day of the check. |
| `DELETE /api/v1/claim-tracker/documents/{document_id}` | Also removes where its claims were seen, and queued claims that were seen nowhere else. |
| `POST /api/v1/claim-tracker/documents/{document_id}/check-again` | For a text whose check failed or had no AI. The text of a complete check is no longer stored. |
| `GET /api/v1/claim-tracker/claims` | Newest first. `q` searches the claims and their explanations. |
| `POST /api/v1/claim-tracker/claims` | A claim that you checked. The same words twice give 409. |
| `POST /api/v1/claim-tracker/claims/import` | A UTF-8 CSV with the columns claim, verdict, explanation, source_url and, if you like, checked_on. |
| `POST /api/v1/claim-tracker/claims/sample` | Checked claims about an invented town. |
| `GET /api/v1/claim-tracker/claims/export` | All checked claims as CSV, in the form that the import reads. |
| `GET /api/v1/claim-tracker/claims/{claim_id}` | One checked claim, and in how many places it was seen. |
| `PUT /api/v1/claim-tracker/claims/{claim_id}` | Corrects the version you read. The date of the check becomes today. |
| `DELETE /api/v1/claim-tracker/claims/{claim_id}` | Also removes where it was seen. |
| `GET /api/v1/claim-tracker/claims/{claim_id}/sightings` | The texts that repeated this claim, newest first. |
| `GET /api/v1/claim-tracker/queue` | Claims without a check, most repeated first. |
| `POST /api/v1/claim-tracker/queue/{queue_id}/resolve` | Gives a queued claim a verdict and moves it to the checked claims, with everywhere it was seen. |
| `POST /api/v1/claim-tracker/queue/{queue_id}/link` | The queued claim repeats this checked claim. |
| `POST /api/v1/claim-tracker/queue/{queue_id}/dismiss` | Takes a claim out of the queue without a verdict. If a later text repeats it, it returns. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
