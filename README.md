# tv2arr

tv2arr watches [TV3 Play](https://play.tv3.lv/filmas/), [Apollo Kino](https://www.apollokino.lv/movies), [LSM Telpa](https://telpa.lsm.lv/filmas), [Kino Bize](https://www.kinobize.lv/lv/repertuars/viss-repertuars), [Forum Cinemas](https://www.forumcinemas.lv/filmas/sobrid-kinoteatri), and [Kino Galerija](https://www.kinogalerija.lv/index.php/lv/sodien-2). It matches listings through Seerr and requests movies originally made in Latvian or English.

## Run on your LAN

1. Copy `.env.example` to `.env`. Set the Docker host's private IPv4 address, the permitted LAN subnet in CIDR notation, and an administrator password of at least 12 characters. Set `PUID` and `PGID` to the host account's numeric user/group IDs (`id -u` and `id -g`); both default to 1000. A random password can be generated with `openssl rand -hex 24`. Keep the file private (`chmod 600 .env`).
2. For a first installation, copy `compose.example.yaml` to `compose.yaml` and customize it for your server. Create the data directory beside that file with `sudo install -d -m 0700 -o 1000 -g 1000 ./data`, replacing the IDs if you configured different `PUID`/`PGID` values. Then run `docker compose up -d --build` on the Docker host. Keep an existing `compose.yaml` when updating.
3. From a permitted LAN device, open `http://<host-lan-ip>:8080` and sign in.
4. In **Settings → Connections**, enter your Seerr base URL and its API key from **Settings → General** in Seerr. Choose **Test connection and save**. The URL must be reachable from the tv2arr container. If Seerr is in another Compose project, use its published LAN URL or connect both services to a shared Docker network and use its service name. Check that Seerr has a working Radarr configuration.
5. The first scan starts after settings are saved. You can also use **Scan now** on the overview. Open **Movies** or **Review queue** to verify matches and request eligible films.

Compose publishes the UI on the configured host IPv4 address and the app checks the connection's source IP against the configured subnet. This setup expects Docker Engine on Linux with LAN client addresses preserved. Use a Docker-aware ingress firewall to permit that subnet and block guest, WAN, and other networks. Keep router port forwarding and public tunnels disabled for this port. Verify both a permitted LAN connection and rejection from outside the subnet. The default Compose UI uses HTTP on the trusted LAN.

After you sign in, tv2arr remembers this browser across browser and server restarts while the client keeps the same LAN IP. The cookie expires after one year without a request. Each request renews it. Sign out to forget this browser. Changing the administrator password, clearing cookies or connecting from a different IP requires a new sign-in. A different browser at the same IP still needs the password.

## Scans and requests

- Scans run every six hours by default. Movie lookup runs as part of a scan and starts shortly after you connect or successfully retest Seerr. Movies from the first scan are eligible for automatic requests too.
- **Settings → Scans & Requests** controls the scan interval, request mode, and automatic request limit. Each settings tab saves independently, so these options can be configured before connecting Seerr.
- Scan activity tables show the source and Listed, New and Requested counts in separate columns. Requested counts only new submissions sent during that source's scan; Notes preserves setup messages and errors. Older saved scan summaries are split into the same columns when displayed.
- On **Overview**, select **View history** to open **History → Nightly maintenance**. On either page, select an activity row to read its saved log. On phones, tap a compact row to see the counts and notes. You can also focus the timestamp and press Enter or Space. New scan logs include the film and reason for each failed lookup. Older entries show only what was recorded at the time.
- Apollo Kino uses its public JSON feed at `https://www.apollokino.lv/xml/Events/`, fetching the catalogue and metadata once per scan. It includes current and upcoming releases; ballet, concert and opera genres and events not marked as movies are skipped. Seerr still verifies the original language, independently of dubbed screening languages. Failed, empty or malformed feeds preserve the last successful Apollo listings and log an error; the other sources continue scanning.
- LSM Telpa replaces REplay.lv. Scans read every page of **Visas filmas** (category 8279), skipping clips and non-video entries. The catalogue supplies original titles, production years and posters. Known genre suffixes are removed from Latvian titles for matching. A failed, empty or incomplete catalogue leaves the last successful listings intact.
- Kino Bize scans the cinema schedule for regular, children's, 60+ and classic films. Repeat screenings share one film ID. Theatre, events and identified short-film programmes are skipped. The scanner checks each new film's page for its international title, production year and image. Seerr verifies the original language independently of the screening language.
- Forum Cinemas supplies current and upcoming films through its [public XML feed](https://www.forumcinemas.lv/xml/Events/). One request per scan retrieves Latvian and original titles, production years and posters. The scanner skips performances, exhibitions, secret screenings and identified episode collections. It removes known festival and edition labels and trailing years before matching. Invalid or empty feeds leave the last successful listings intact.
- Kino Galerija uses the K.Suns weekly schedule and groups repeat screenings by event ID. The scanner verifies the Latvian title against the event page and reads the original title, production year and poster when available. It ignores sidebar promotions. Films without a clear production year require manual matching.
- Existing REplay source settings and request history carry over. Telpa assigns different movie IDs, so the first successful scan retires the old listings and matches Telpa films afresh. Ignored REplay listings remain in **Ignored**, but the choice does not automatically apply to new Telpa listings.
- tv2arr first looks for a unique movie with the same title and year. It ignores accents on Latin letters when comparing titles, so “O vanocni hvezde” matches “O vánoční hvězdě”. If no year matches exactly, it accepts a single same-title movie released one year earlier or later. Ties go to the review queue, where you can search Seerr or enter a TMDB movie ID. Seerr must confirm the original language is Latvian or English before a request can be sent.
- Searches with no movie candidates show **Missing from TMDb** in the review queue and a dedicated movie filter. tv2arr retries them during scans once 24 hours have passed, while they remain on their source. This means Seerr found no candidates, not that absence from TMDb has been confirmed: try alternative titles or match by TMDb ID. If the movie is genuinely missing, contribute a TMDb entry with its IMDb ID. Search errors are logged separately and do not mark movies as missing. Existing unmatched listings are searched again after upgrading.
- Movie titles use the matched movie's original title from Seerr when available, then the source's original title, then its Latvian listing title. The Latvian title remains secondary text on the detail page. Existing matches also use original titles from their saved search results.
- **Ignore movie** on a movie profile hides that listing from every view except **Ignored**, excludes it from dashboard listing counts, and skips its lookups and requests. The choice survives rescans, rematching and restarts. Ignored listings remain accessible even after leaving their source. **Restore movie** keeps the saved match and resumes normal handling; in Automatic mode, restoring a present listing starts a scan. Ignoring does not cancel an existing Seerr request or delete request history.
- Manual mode is the default. Preview mode disables sending. Automatic mode requests all eligible, unrequested matches still on the source, including existing movies and manually saved matches. Enabling Automatic mode or saving an eligible match in that mode starts a scan. The per-scan cap counts new requests sent across all sources; remaining movies are handled on later scans. Movies already requested or available in Seerr are recorded without submitting another request.
- **Settings → Sources** lists every source with independent **HD requests** and **4K requests** checkboxes. HD is enabled by default. Selecting both requests both versions; clearing both disables requests for that source while scans and matching continue. The choices apply to manual and automatic requests, and saving changed choices in Automatic mode starts a scan. Existing installations retain the quality selected by the previous global 4K switch.
- Local history tracks one request per TMDB movie and quality across sources. HD and 4K requests count separately toward the per-scan cap and appear separately in History. tv2arr checks the selected quality in Seerr before submitting, even after the local record expires. Existing history is retained under the previously configured quality during upgrade. If a submission has an uncertain outcome, use **Check Seerr again** on the movie to reconcile it.
- Nightly maintenance at 04:00 Europe/Riga deletes movie request history past its first anniversary and catches up when the container restarts. **History → Movie history** shows paginated requests in a compact table. **History → Nightly maintenance** shows the scan and maintenance log, including deletion counts, errors and the latest cleanup even when it falls outside the recent log entries.

## Gotify review alerts

1. In [Gotify](https://gotify.net/docs/pushmsg), open **Apps**, create an application for tv2arr and copy its application token.
2. Open tv2arr at the LAN address you want to use on your phone. Go to **Settings → Gotify** and enter the Gotify server URL reachable from the container and the application token. Use the base URL without `/message`.
3. Choose **Send test and save**. Check that the test arrives and its link opens the review queue. tv2arr saves the connection only when Gotify confirms the test.

Scans send one alert per newly discovered source listing that needs a match, has no TMDb candidates or lacks a verified original language. Each alert links to the movie in tv2arr. This works in all request modes. Listings already known when you connect are skipped. Unfinished lookups wait for a result.

Confirmed alerts stay sent across rescans and restarts. If delivery fails, the scan log shows an error. Pending alerts retry on the next successful source scan while the listing is present, visible and still needs review. **Disconnect Gotify** removes the saved token and stops alerts.

## Storage and updates

The `./data` directory beside `compose.yaml` holds the SQLite database, bind-mounted at `/data` in the container. Compose runs the service as `${PUID:-1000}:${PGID:-1000}`; the directory and its contents must be owned by those IDs and writable by that user. It includes the Seerr API key and any saved Gotify token, so protect directory backups. For a file-level backup, stop tv2arr before copying `./data` and start the service again afterward. The directory is excluded from Git and the Docker build context.

When changing the user/group for an existing installation, add the `user` setting to your server's `compose.yaml` and set `PUID`/`PGID` in its existing `.env`. Stop tv2arr, update ownership, and recreate its container. For the default IDs:

```sh
docker compose stop tv2arr
sudo chown -R 1000:1000 ./data
docker compose up -d --force-recreate tv2arr
```

Use your configured IDs instead of `1000:1000` when different. No image rebuild is needed for this user/group change.

Releases ship `compose.example.yaml`; your customized `compose.yaml` is untracked local/server configuration and should be preserved during uploads. Compose uses the stable local image name `tv2arr:local`; the application version comes from `VERSION` and is checked against the Python package during the image build. No Compose version edits are needed between releases. For an older installation, change `image` to `tv2arr:local` and remove `build.args.TV2ARR_VERSION` once, retaining `build.context: .` and your other settings. Older configurations that still pass that argument also build successfully; its value is ignored. Compare the example for any other required configuration changes, then run `docker compose up -d --build` after uploading an updated release. Keep `./data` to preserve settings and history.

### Moving an existing installation to ./data

While the old storage mount is still configured, stop the service without removing its container. Starting with an empty `./data` directory, copy the existing data out of that stopped container:

```sh
docker compose stop tv2arr
mkdir -p ./data
docker compose cp tv2arr:/data/. ./data
sudo chown -R 1000:1000 ./data
sudo chmod 700 ./data
```

Use your configured `PUID:PGID` instead of `1000:1000` when different. In your existing server `compose.yaml`, change the service's storage mapping to `./data:/data` and remove the old top-level named volume declaration. Recreate the container with `docker compose up -d --force-recreate tv2arr`. This mount change does not require an image rebuild. Verify that settings and history are present before removing any old Docker volume.

Matched movies use their TMDB poster supplied through Seerr, falling back to the source image when no poster is available. Scans fetch posters for existing matches that have not had one checked yet. The interface bundles Inter and the Font Awesome Free 7.2.0 solid and regular fonts with their licenses in `tv2arr/static/fonts/`.

## Development

Install `requirements.txt` in a Python 3.14 virtual environment. Run `python -m unittest discover -s tests` for the integration tests.
