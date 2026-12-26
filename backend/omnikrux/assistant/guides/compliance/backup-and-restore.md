---
title: "Backup and restore"
---
# Backup and restore

Each app keeps its own database on its own volume: the hub, Monitoring, Email, Calendar, Cloud, Compliance, Security and Assistant. Back up each one. The Kubernetes app keeps no data.

The agent terminal keeps its files on the `agents-data` and `agents-home` volumes. The backup command does not cover them; copy them yourself if you need them.

A backup is made while the app runs. It is a folder such as `hub-20261213T020000000000Z` with the database and a short description of it. It does not contain the secret key.

Backups are not encrypted. Mail headers, calendar data, inventory and the audit log can be read by whoever holds one, so store them encrypted and limit who can reach them.

Every backup, restore, restore test and key export is written to the [audit log](https://omnikrux.com/docs/user/compliance/audit-log). Add `--by <name>` to any command to say who ran it. A command refused before it reaches the app's database or the audit log, for example a wrong folder or another app's backup, is not recorded.

## Back up

With Compose, for each app you run (`hub`, `monitoring`, `email`, `calendar`, `infra` for Cloud, `compliance`, `secops` for Security, `assistant`):

```bash
docker compose exec -T hub python -m omnikrux.backup backup /data/backups/manual
```

Then move the backups off the volume, to storage on another machine:

```bash
docker compose cp hub:/data/backups/manual/. ./backups
docker compose exec -T hub rm -rf /data/backups/manual
```

With Helm, where the release is `omnikrux` (the deployments are `<release>-omnikrux-<app>`):

```bash
kubectl exec deploy/omnikrux-omnikrux-hub -- python -m omnikrux.backup backup /data/backups/manual
kubectl exec deploy/omnikrux-omnikrux-hub -- tar cf - -C /data/backups/manual . | tar xf - -C ./backups
kubectl exec deploy/omnikrux-omnikrux-hub -- rm -rf /data/backups/manual
```

## On a schedule

OmniKrux can do this itself. In Settings, Address and secret key, open Backups and choose "Every day" or "Every week" (Sunday), the hour in UTC, and how many backups to keep for each app (1 to 14). It is off until an administrator turns it on. Once it is on, the card shows the next planned backup in your own time.

- The hub and each app that keeps data back up their own database, while they run, without a restart. The first backup is made within minutes of turning it on.
- The copies are in `/data/scheduled-backups` on each app's own volume, as `<app>-<time>` folders. With Compose or Helm, mount another disk on `/data/scheduled-backups` if you want them off the data disk.
- An old backup is deleted only after a new one is complete, and only folders that OmniKrux made for that app: your own folders and backups of other apps in the same place stay.
- Once a month the newest backup of each app gets a restore test. Both the backups and the tests appear in the [audit log](https://omnikrux.com/docs/user/compliance/audit-log) as made by "schedule", and in the Compliance facts.
- If a run fails (for example the disk is nearly full), you get one notice, and Settings shows the reason until a run works. A failed backup is tried again an hour later. A failed restore test is tried again with the next backup.
- These copies are on the same disk as the data. They help against a broken database or a bad update, not against a lost disk. They do not hold the secret key: export it once and keep it somewhere safe (see below). Restoring stays the command in this guide.

To run it from your own scheduler instead, for example every night at 02:00:

```text
0 2 * * * cd /srv/omnikrux && docker compose exec -T hub python -m omnikrux.backup backup /data/backups/manual --by cron && docker compose cp hub:/data/backups/manual/. /srv/backups && docker compose exec -T hub rm -rf /data/backups/manual
```

## The secret key

Without the key, the stored credentials in a backup cannot be read. Export it once for each app that has one (the hub, Monitoring, Cloud, Compliance, Security and Assistant), and again if you change it:

```bash
docker compose exec -T hub python -m omnikrux.backup export-key > hub.key.new && mv hub.key.new hub.key
```

Write to a new file first, as above: `> hub.key` would empty the old copy even when the export fails.

Keep the key in your secret manager, never next to the backups. If you set `OMNIKRUX_SECRET_KEY`, the key is not on the volume: keep that value instead.

## Restore test

A restore test restores a backup into a scratch folder, opens it, checks that the key matches and, for the hub, checks the audit chain. It changes no data. It needs free space on the volume of about twice the backup's size. Run it at least once a year, and after an upgrade. To test or copy a scheduled backup, use its folder in `/data/scheduled-backups` instead of `/data/backups/manual`:

```bash
docker compose exec -T hub python -m omnikrux.backup test /data/backups/manual/<folder>
```

The result is in the audit log as "Ran a restore test". The hub keeps the time of each app's last backup and last passed restore test.

To test a backup that is no longer on the volume, mount it:

```bash
docker compose run --rm -v "$PWD/backups:/backups:ro" hub python -m omnikrux.backup test /backups/<folder>
```

The app runs as user 10001. On Linux, let that user read what you mount: `sudo chown -R 10001:10001 backups hub.key`.

## Restore

Stop the app, restore, start it again. For an app other than the hub, leave the hub running: it records the restore.

```bash
docker compose stop hub
docker compose run --rm -v "$PWD/backups:/backups:ro" hub python -m omnikrux.backup restore /backups/<folder> --overwrite
docker compose start hub
```

- Without `--overwrite` an existing database is never replaced.
- The replaced database stays on the volume as `omnikrux.replaced-<time>.db`. Delete it when you no longer need it.
- A backup from a newer OmniKrux is refused. An older one is upgraded.
- On a new or empty volume, add the exported key, mounted on its own: `-v "$PWD/hub.key:/run/hub.key:ro"` before the service name, and `--key /run/hub.key` at the end. With `OMNIKRUX_SECRET_KEY`, set that value and leave `--key` out.

After restoring the hub:

- Everyone is signed out.
- Agent connections ask you again before applying and before deleting. A connection keeps "Ask me before applying changes" and "Ask me before deleting" off only if the replaced database had them off.
- Grants removed, people disabled and service tokens revoked after the backup are back. Review them. The restore command lists the people who are back, with their hub role, and the people who got a new password since the backup (their old password works again).
- If the replaced database can't be read, all access tokens and open invites are cancelled, and the answer says so. Make new ones.
- Audit records written after the backup are only in the replaced database. Keep it, or export before you restore.
- The backup's own audit record shows as interrupted, because it was still open when the copy was made.

After restoring Cloud, its OpenTofu state is as old as the backup: resources created since then are not in it. Check each environment for drift and read the plan before you apply anything, or you can pay for duplicates.

### With Helm

A restore test and a key export run in the running app:

```bash
kubectl exec deploy/omnikrux-omnikrux-hub -- python -m omnikrux.backup test /data/backups/manual/<folder>
kubectl exec deploy/omnikrux-omnikrux-hub -- python -m omnikrux.backup export-key > hub.key.new && mv hub.key.new hub.key
```

To restore, scale the app to 0, run one pod that mounts its volume, then scale back. For the hub:

```bash
kubectl scale deploy/omnikrux-omnikrux-hub --replicas=0
```

```yaml
# restore.yaml
apiVersion: v1
kind: Pod
metadata:
  name: omnikrux-restore
  labels: {app.kubernetes.io/instance: omnikrux, omnikrux/component: hub}
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 10001
    runAsGroup: 10001
    fsGroup: 10001
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: restore
      image: <the exact image and tag of the app's deployment>
      securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
      command: [sleep, "3600"]
      volumeMounts: [{name: data, mountPath: /data}]
  volumes:
    - name: data
      persistentVolumeClaim: {claimName: omnikrux-omnikrux-hub-data}
```

```bash
kubectl apply -f restore.yaml
kubectl wait --for=condition=Ready pod/omnikrux-restore
tar cf - -C ./backups <folder> | kubectl exec -i omnikrux-restore -- tar xf - -C /data
kubectl exec omnikrux-restore -- python -m omnikrux.backup restore /data/<folder> --overwrite
kubectl exec omnikrux-restore -- rm -rf /data/<folder>
kubectl delete pod omnikrux-restore
kubectl scale deploy/omnikrux-omnikrux-hub --replicas=1
```

On a new, empty volume, copy the key in too and add `--key /tmp/hub.key` to the restore:

```bash
kubectl exec -i omnikrux-restore -- sh -c 'cat > /tmp/hub.key' < hub.key
```

A newer image would upgrade the database past what the deployment knows, so use the same tag.

For another app, change `hub` to its name in the labels and the claim, and give the pod that deployment's `OMNIKRUX_JOIN_KEY` and `OMNIKRUX_HUB_URL` so the hub can record the restore.
