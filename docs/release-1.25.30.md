GrowMaster 1.25.30 lets the Android app update without uninstalling it.

- **Android updates:** every APK is now signed with the same key, so later versions install over this one.
- **First load:** Home no longer fails when several requests create the sales settings at the same time.

### Android: uninstall one last time

Earlier versions were signed with a different key each time, so 1.25.30 cannot be installed over them.

1. Open the POS on the phone while it is connected and check that all sales are synchronized. Unsynchronized sales are stored only on the phone and are lost when the app is removed.
2. Note the server address.
3. Uninstall GrowMaster, install `GrowMaster-Android-1.25.30.apk`, enter the server address and sign in.

Data on the server is not affected.

### Upgrade

Create a backup before upgrading. The database structure does not change.
