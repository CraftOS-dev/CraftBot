# Docusign: Integration Reference

eSignature REST API v2.1 at `{base_uri}/restapi/v2.1/accounts/{account_id}`.
Spec: `esignature.rest.swagger-v2.1.json` in `docusign/OpenAPI-Specifications`.
Every request was checked against it.

## Essentials

- **Auth.** Authorization code with PKCE and no secret at
  `account.docusign.com/oauth` (developer accounts: `account-d.docusign.com`),
  scopes `signature` and `extended`. Docusign has no tokens to paste and no open
  registration of apps.
- **The app.** Either `DOCUSIGN_SHARED_CLIENT_ID`, or the integration key that
  the user types. In Settings, Apps and Keys: "No" for the client secret,
  Authorization Code Grant with PKCE, redirect `http://localhost:8765`. A new
  key works for developer accounts only until it is approved ("Go-Live"); then
  the redirect must be added again for production.
- **Tokens.** An access token lives 8 hours. With `extended` every renewal gives
  a refresh token for 30 more days.
- **Identity.** `/oauth/userinfo` gives the user and their accounts. The default
  account is taken unless the user typed another one. `base_uri` differs by
  account.
- **Values are text**, also numbers and `"true"`.
- **Limits.** 3,000 requests an hour for the whole Docusign account, and a short
  limit over 30 seconds. Too many requests come as 429, or as 400 with
  `HOURLY_APIINVOCATION_LIMIT_EXCEEDED` or `BURST_...`. The client waits up to
  35 seconds. Docusign also wants at most one look at an envelope every 15
  minutes.
- **Errors in a good answer.** Lists of recipients, documents and envelopes
  answer 200 with `errorDetails` in single rows. The client checks them.
- **Files** go as Base64 in the JSON, at most 25 MB each.
- **Fields** are placed by words in the document (anchors) or by coordinates of
  72 to an inch.
- **Reminders and expiry** are set together: the half that is not sent is
  switched off, so the client sends the old one again.
- **Deleting** is a move into the folder `recyclebin`, for templates too. An
  envelope under way is voided by it.
- **Bulk send.** The client makes the list, lets Docusign test it against the
  template, and removes it when the test fails.
- **No listener.** Docusign sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Docusign, type the integration key and
   `demo`, sign in on the page that opens.
2. "How many envelopes do I have left?" → `get_docusign_account`
3. "Draft an envelope with this PDF for me to sign next to 'Signature:', and
   show it to me" → `send_docusign_envelope` with `draft`, `get_docusign_link`
4. "Send it" → `send_docusign_draft`
5. "What waits for my signature?" → `list_docusign_envelopes`
6. "Make a template NDA from this file with the role Client and a text field
   Company, and send it to me" → `create_docusign_template`,
   `send_docusign_template`
7. "Who has not signed yet? Remind them" → `list_docusign_envelopes`,
   `resend_docusign_envelope`
8. "Save the signed copy to my Downloads" → `download_docusign_documents`
9. "What did they write in the fields?" → `get_docusign_answers`
10. "Void the other one, it was a test, and delete the template" →
    `cancel_docusign_envelope`, `delete_docusign_template`
