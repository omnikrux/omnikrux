---
title: "Servers"
---
# Servers

A plain Linux server can show its processor, memory, disks, network, temperatures and failed services in Monitoring, with 30 days of history and incidents, without Prometheus and without Kubernetes. A small program on the server reads those numbers and sends them to OmniKrux once a minute.

## The Servers page

**Servers** in the Monitoring sidebar lists every machine in one place, with where each one comes from: **Reports itself** for servers with the small program, or the name of the Prometheus that knows it. Each row shows its state, processor, memory, the fullest disk and the load. Servers with a problem come first, then the rest by name. Search finds a server by name, and when more than one source is connected a filter shows one source at a time.

The same machine known both ways shows as two rows, one per source. Nothing warns about it.

A source that is slow or down doesn't hold up the page. The other servers show at once and the page says which source did not answer. Each source shows its first 200 servers by name and says how many there are; search looks through all of them.

With nothing connected yet, the page offers two buttons: **Install a small program** and **I already use Prometheus**.

### Servers from Prometheus

If you run Prometheus with node_exporter on your servers, connect that Prometheus as a source (see [Add a source by hand](https://omnikrux.com/docs/user/monitoring/sources)) and its machines list on this page, with nothing to install. Add node_exporter's systemd option to also see failed services.

Each of these rows can lead on:

- **Dashboard** opens the ready-made nodes dashboard of a project that uses that source, set to this machine.
- **Logs** opens its logs in Explore, when a connected Loki labels its logs with the host name (`host`, `hostname`, `instance` or `node`).
- **Grafana** opens your Grafana, when one is connected.

A button that has no place to go isn't shown.

## Before you start

- OmniKrux needs its public address, the one your servers can reach. Set it in OmniKrux **Settings**. Without it, OmniKrux can't give you the commands.
- The server needs systemd, Python 3.6 or newer, and `curl`. Nothing else is installed.
- Use `https`. Plain `http` is accepted only for a local address (a private network, or the same machine); with any other `http` address OmniKrux shows no commands.

## Add a server

Choose **Add a server** (or **Install a small program** on an empty page), type a name, and choose **Add and show the commands**. OmniKrux shows the key once and two commands. A line under them says **Waiting for the first report** and changes to **The first report arrived** as soon as the server reports. Run them on the server:

```bash
curl -fsSL https://omnikrux.example.com/server/install.sh -o omnikrux-server.sh
sudo sh omnikrux-server.sh
```

The script asks for the key on the terminal, so the key never shows in your shell history or in a list of running programs. For an automated install, put it in the `OMNIKRUX_KEY` environment variable instead. The script then:

- makes a system user `omnikrux-server` without a shell or a home folder;
- puts the program in `/usr/local/lib/omnikrux-server/` and the key in `/etc/omnikrux-server/key` (readable only by root and that user);
- adds one systemd service, `omnikrux-server`, starts it, and waits until OmniKrux accepts the first report.

Closed the window before saving the key? Open the server and choose **Make a new key**. Do the same when you worry someone else has the key: the old key stops working at once. Then run the script on the server again and paste the new key.

## What the program does, and what it never does

- It reads `/proc`, `/sys`, the free space of local disks and `systemctl`'s list of failed services, and sends one report a minute, with the key in a header.
- It never opens a port, never takes a command from OmniKrux, and never runs as root. The service runs with no extra privileges, a read-only view of the system and at most 64 MB of memory.
- It writes nothing to disk, so a full disk doesn't stop it.
- Network drives, memory-only file systems and read-only images are never asked for their space. A disk that hangs is skipped, and the reports go on.
- It sends the host name, the system and kernel version, mount points, sensor names and the names of failed services. It never sends a process list, logs, file contents or user names.

If OmniKrux can't be reached, the program waits 1, 2, then 5 minutes between tries, and sends fresh numbers when it comes back.

## One server

Select a server that reports itself to see its host, system, kernel, cores and last report, every disk, its temperatures and its failed services. Charts show the processor, memory, load, network, disk traffic and temperature for 1 hour, 24 hours, 7 days or 30 days, with gaps where it did not report. Its open incidents link to Alerts.

Someone who can change Monitoring also sees **Pause** (or **Resume**), **Limits**, **Make a new key** and **Delete**. Delete asks for the name of the server to be typed. Someone who can only read sees the server and its charts, with no key and no buttons.

A server's state reads **Reporting**, **Silent since** a time, **Waiting for the first report** or **Paused**.

## Limits and incidents

Each server has its own limits, set with **Limits**. Leave one empty to turn it off and stop its incidents.

| Limit | Default | Range |
| --- | --- | --- |
| No report for | 5 minutes | 3 to 1440 minutes |
| Disk full (the fullest disk) | 90% | 50 to 99% |
| Memory used | 95% | 50 to 100% |
| Processor busy | off | 50 to 100% |
| Temperature (the hottest sensor) | off | 40 to 110 °C |

- A number opens an incident after 10 minutes over its limit, and closes it after 10 minutes under it. A number that goes up and down around its limit keeps one incident.
- A server that stops reporting is critical; a number over its limit is a warning. Incidents open as the incident settings say (see [Alerts](https://omnikrux.com/docs/user/monitoring/alerts)).
- While a server is silent, only its silent incident opens; the others stay as they are. Its next report closes the silent incident.
- When OmniKrux itself was off, or the hub couldn't be reached, no server is called silent for that time, and nobody is woken when it comes back.
- A quiet maintenance window in Calendar that names the server (case doesn't matter) keeps it quiet. A paused server opens nothing.

## Update and remove

- **Update:** download the script again and run it. It replaces the program; press Enter when it asks for a key to keep the one it has.
- **Remove:** `sudo sh omnikrux-server.sh remove` stops the service and deletes the program, the key and the user. Then delete the server in Monitoring, which also deletes its history.

Containers on the server aren't shown yet.
