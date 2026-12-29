# Typeform

Make and change forms, read and sum up responses, translate forms, and set
their look.

## Multi-account
- One connected account = one Typeform user. Every action accepts an optional
  `account`. Omit it to use the primary account.
- `get_typeform_account` shows the user and their workspaces.

## Essentials
- **Names work.** Give a form by its title, link or id, and a question by its
  text. A wrong name answers with the names there are.
- **A new form is live at once.** Give the user the `link`. Use `public: false`
  when they want to look at it first, and `update_typeform` to open it.
- **Questions** are simple objects:
  `{"question": "...", "type": "multiple_choice", "choices": ["A", "B"]}`.
  Ask one thing in each question, and few of them.
- **Changing questions** keeps the answers, except to a question or choice that
  is deleted. A question cannot change its type: add a new one instead.
- **"How is the survey going?"** is `summarize_typeform_responses`: it counts
  choices, averages and NPS. Do not count single responses yourself.
- **Reading responses.** `list_typeform_responses` for the newest,
  `find_typeform_responses` for answers that match, `save_to` for all of them as
  a CSV file. Responses of the last minutes may be missing.
- **Answers are personal data.** Show only what the user asked for.
- **Logic and scores** are in the full definition: `get_typeform` with `whole`,
  change it, then `replace_typeform_definition` with all of it. Logic names
  questions by `ref`.
- **Hidden values** come with the link: `...#source=newsletter`. The form must
  list them in `hidden`.
- **Confirm first** before deleting a form, question, response or workspace.
  Nothing of it comes back.
