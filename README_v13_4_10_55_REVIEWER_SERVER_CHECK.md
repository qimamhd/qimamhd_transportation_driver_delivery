# 13.0.4.10.55 - Reviewer permission checked on the server

- "إكمال السائق", "بدء المراجعة", "قبول جميع السطور" and "اعتماد" on the delivery batch now
  require the driver-request reviewer group (managers included) inside the method, not only
  through hidden buttons and model access rights.
- Internal calls under sudo (the app's period close calls `action_mark_done`) are unaffected.
- "إكمال السائق" button is now limited to reviewers in the form, like the other review buttons.
