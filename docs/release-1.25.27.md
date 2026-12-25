GrowMaster 1.25.27 removes two duplicated server addresses.

- **Restoring .gmbak backups:** the restore for server-side `.gmbak` files could never run, because the JSON restore used the same address. It now has its own address, `POST /api/system/backups/{name}/restore`. A failed database restore leaves the current database unchanged. There is no button for it yet; it needs an Admin licence, like the JSON restore.
- **Finish valve group:** a second, unused copy of this action was removed. The button works as before.
- **JSON backups:** backup and restore in the Backup Center are unchanged.

### Upgrade

Create a backup before upgrading. The database structure does not change.
