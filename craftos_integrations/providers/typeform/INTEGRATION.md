# Typeform: Integration Reference

REST API at `https://api.typeform.com`. Spec:
`www.typeform.com/developers/openapi.json`. Every request was checked against
it. `GET /me` is only in the list of scopes.

## Essentials

- **Auth.** `Authorization: Bearer` with a personal token (`tfp_...`, does not
  expire) or a sign-in token.
- **One click** needs `TYPEFORM_SHARED_CLIENT_ID`. Typeform takes an app without
  a secret when its description is a public file. Put this JSON on an https
  address, and use that address as the id:

  ```json
  {
    "client_id": "https://craftbot.live/oauth/typeform.json",
    "client_name": "CraftBot",
    "redirect_uris": ["http://localhost:8765"],
    "token_endpoint_auth_method": "none"
  }
  ```

  `client_id` must be the address itself. The file must come as
  `application/json`, without a redirect. Registering by request is only open to
  apps on Typeform's list.
- **Data centers.** The newer European accounts live on `api.typeform.eu`; the
  client finds out when connecting. Others keep only their responses in Europe:
  the form says where, in `_links.responses`, and the client uses that server
  for responses and webhooks.
- **Identity.** `GET /me` gives the alias and email.
- **A dead token** answers 401, or 403 with the code `AUTHENTICATION_FAILED`.
- **Limits.** Two requests a second for each account. The client tries again
  after a 429.
- **Changing questions** means sending the whole form with `PUT`. The client
  reads it, changes one part and sends it back with the ids, so answers stay.
  Things around the questions go with `PATCH`.
- **Workspaces.** A new form needs one. The default workspace is taken, else the
  first.
- **Responses** come 1,000 at a time and may be up to 30 minutes late. Pages go
  back in time with `before`, the id of the last one.
- **Summaries** are counted by the client, over at most 50,000 responses.
- **Files** that people uploaded need the token. The client takes only the path
  of such an address, so the token goes to Typeform alone.
- **Deleting responses** answers at once and takes some time.
- **No listener.** Typeform sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Typeform, paste a personal token with all
   scopes.
2. "Make a short survey about our newsletter: rating, a choice and a text, and
   give me the link" → `create_typeform`
3. "Add a question for the email at the start" → `add_typeform_questions`
4. "Make the email required" → `update_typeform_question`
5. "Translate it into Japanese" → `translate_typeform`
6. Fill in the form two times. "What did people answer?" →
   `summarize_typeform_responses`, `list_typeform_responses`
7. "Save all answers as a CSV in my Downloads" → `list_typeform_responses` with
   `save_to`
8. "Give it our blue: #0057FF" → `create_typeform_theme`, `update_typeform`
9. "Close the form" → `update_typeform`
10. "Delete the survey and the theme" → `delete_typeform`,
    `delete_typeform_theme`
