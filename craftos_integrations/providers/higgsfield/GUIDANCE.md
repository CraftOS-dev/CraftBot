# Higgsfield

Image, video, audio and 3D generation in the user's own Higgsfield account,
billed to their plan credits: generate, edit (upscale, cut out, outpaint,
reframe, voice change, dubbing, motion transfer), reuse characters and
voices, analyze videos, and post to TikTok.

## Multi-account
- One connected account = one Higgsfield user. Every Higgsfield action
  accepts an optional `account` (email, nickname, or a unique fragment).
  Omit it to use the primary account.
- To add a second account, the user signs out of higgsfield.ai in the
  browser first, then connects again: the sign-in uses the browser's
  Higgsfield session.
- Team workspaces: `list_higgsfield_workspaces` shows them; confirm which
  one to bill before switching with `select_higgsfield_workspace`.

## Essentials
- **Credits.** Every generation and edit spends credits. Before a costly
  request (video, many images, upscales) price it with
  `estimate_higgsfield_cost`; pass its `quote_ref` to the generate action to
  run exactly the quoted request. `get_higgsfield_balance` shows what is
  left. When a call fails for credits or plan limits, call
  `get_higgsfield_plans` and give the user the checkout links it returns;
  never buy anything.
- **Models.** Leave `model` as `auto` unless the user names a model or the
  task needs a specific one. `explore_higgsfield_models` lists models
  (`type` image, video, audio or 3d); `action: get` with a `model_id` gives
  that model's aspect ratios, durations, extra fields and media roles. Put
  extra fields in `options` by those exact names.
- **Inputs.** Generations take media ids, never URLs or local paths. Upload
  a local file with `upload_file_to_higgsfield`, import a web file with
  `import_higgsfield_media_url`; a finished job_id also works as an input.
  `references` takes plain ids (role `image`) or `{value, role}` objects
  with a role the model declares (`start_image`, `end_image`, `video`,
  `audio`...).
- **Results.** Image, audio and edit actions wait for the result by default
  and return its URLs. Videos take 1-3 minutes: they return job ids; then
  `wait_for_higgsfield_jobs`. `download_higgsfield_results` saves a
  finished job's files to a folder the user names.
- **Never resubmit blindly.** If a generation times out, the job may still
  exist: check `list_higgsfield_generations` (with `only_completed: false`)
  before sending it again.
- **Many different requests.** For 2-12 independent prompts use
  `generate_higgsfield_batch`; `count` on a single action is only for
  variants of the same prompt.
- **Characters.** A reusable face of one person: `train_higgsfield_character`
  (5-20 photos, about 10 minutes, Soul models only) and then generate with
  `model: soul_2` and `options: {soul_id}`. Several subjects, non-people or a
  single image: `create_higgsfield_element`, then write `>>` in the prompt
  where the element goes. Ask the user which they want when it is unclear.
- **Speech.** `generate_higgsfield_audio` with a `voice_id` and `voice_type`
  from `list_higgsfield_voices`. Clone a voice with `clone_higgsfield_voice`
  (10 s to 3 min of clear speech); use it once `list_higgsfield_voices`
  shows it completed.
- **TikTok.** `prepare_higgsfield_tiktok_post` first, show the user the
  privacy options and declarations it returns, then
  `publish_higgsfield_tiktok_post` with their choices. Default to
  `UPLOAD_TO_DRAFT` unless the user asks to post directly. Photos must be
  JPEG or WebP.
- **Everything else** (website builder, 3D scene editor, GPU rental, ads
  studio, workflows): `list_higgsfield_tools` with a word, read the tool
  with `describe_higgsfield_tool`, then `call_higgsfield_tool`.
- **Unlimited generations.** Set `use_unlimited` only when the user asks to
  use their free-trial or unlimited allowance.
