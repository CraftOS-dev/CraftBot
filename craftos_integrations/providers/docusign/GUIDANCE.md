# Docusign

Send documents for signature, follow who has signed, download signed copies,
and work with templates, PowerForms and bulk sends.

## Multi-account
- One connected account = one Docusign user in one Docusign account. Every
  action accepts an optional `account`. Omit it to use the primary account.
- `get_docusign_account` shows the user and how many envelopes are left.

## Essentials
- **An envelope** holds the documents, the people and their fields. Status:
  `created` is a draft, `sent` waits, `delivered` was opened, `completed` is
  signed by all.
- **Confirm before sending.** Emails go out at once. Show the user the files,
  names, emails and the subject first. When something is unclear, use
  `draft: true` and give `get_docusign_link` to look at it.
- **Where to sign.** Put a field next to words that are in the document:
  `{"type": "signature", "at_text": "Signature:", "dx": 70}`. The words must be
  real text in the file. Every place with these words gets a field. Without
  fields the person places the signature.
- **Order.** People sign at the same time unless they have `order` 1, 2, 3.
- **Templates are better** for documents used often. `get_docusign_template`
  shows the roles and field labels, then `send_docusign_template` with `role`,
  `name`, `email` and `values`.
- **The user must sign something?** `list_docusign_envelopes` with
  `waiting_for_me`, then `get_docusign_link`. Never sign for the user. The link
  signs the user in: give it to nobody else.
- **Who has not signed?** `list_docusign_envelopes` with `status: sent`. Then
  `resend_docusign_envelope`. Do not ask again and again about one envelope:
  Docusign allows one look every 15 minutes.
- **Wrong email?** `update_docusign_recipient` corrects it and sends again.
- **Signed copies.** `download_docusign_documents` gives one PDF with the
  certificate.
- **Voiding** (`cancel_docusign_envelope`) cannot be undone and tells everybody
  the reason. Deleting an envelope that is under way voids it too.
