"""From an IPA to an app on the device: App IDs (one per app/extension), app
groups for the apps that need one, optional Increased Memory Limit,
profiles, signing, the loopback install, and our record of what is
installed."""

import calendar
import datetime
import json
import os
import pkgutil
import time
from concurrent.futures import ThreadPoolExecutor

from . import der, icons, state
from .apple import portal as portal_mod
from .device import services
from .log import line as log
from .sign import bundle, codesign


INCREASED_MEMORY = "com.apple.developer.kernel.increased-memory-limit"
IMPORT_INSTEAD = "Import that device's certificate instead"


class InstallError(Exception):
    pass


class Options:
    """remove_extensions: leave app extensions out (saves App IDs: a free
    team gets 10 a week); increased_memory: ask Apple for Increased Memory
    Limit on the main App ID; icon: a picture of the user's as the app's icon
    (a file in app-icons/), "" keeps the app's own."""

    def __init__(self, remove_extensions=False, increased_memory=False, icon=""):
        self.remove_extensions, self.increased_memory, self.icon = remove_extensions, increased_memory, icon

    def json(self):
        return {"remove_extensions": self.remove_extensions, "increased_memory": self.increased_memory,
                "icon": self.icon}

    @classmethod
    def of(cls, d):
        d = d if isinstance(d, dict) else {}
        text = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        return cls(d.get("remove_extensions") is True, d.get("increased_memory") is True, text("icon"))


# Installed: what BariStore keeps of an app it installed (installed.json).
FIELDS = {"bundle_id": "", "original_id": "", "name": "", "version": "", "source_url": "", "ipa_path": "",
          "team": "", "expires": 0, "installed_at": 0, "icon_url": "", "ids": {}, "increased_memory": False,
          "cert_serial": "", "store_key": "", "origin": "", "channel": "", "custom_icon": ""}


class Installed:
    """bundle_id as installed (with .TEAM); ids: the identifier each
    app/extension bundle was installed under (bundle dir -> identifier), so
    a refresh keeps them; increased_memory: as found in the installed
    profile; cert_serial: the certificate it was signed with (while BariStore
    signs with it, a refresh only needs new profiles); store_key, origin,
    channel: where in the catalog it came from, to offer its updates;
    custom_icon: the user's picture it was signed with ("" its own). Keys
    an older BariStore wrote and this one does not know are dropped."""

    def __init__(self, **kw):
        for k, default in FIELDS.items():
            v = kw.get(k)
            if isinstance(default, bool):
                ok = isinstance(v, bool)
            elif isinstance(default, int):
                ok = isinstance(v, int) and not isinstance(v, bool)
            else:
                ok = isinstance(v, type(default))
            setattr(self, k, v if ok else type(default)(default))
        self.options = kw.get("options") if isinstance(kw.get("options"), Options) else Options.of(kw.get("options"))

    def json(self):
        d = {k: getattr(self, k) for k in FIELDS}
        d["options"] = self.options.json()
        return d

    def copy(self, **changes):
        d = self.json()
        d.update(changes)
        d["options"] = changes.get("options", self.options)
        return Installed(**d)

    def shown_icon(self):
        """The icon My Apps shows: the one the app on the device has."""
        return icons.custom_icon_url(self.custom_icon) if self.custom_icon else self.icon_url

    def signing_options(self):
        """The options the app is signed with again (an update, a full
        refresh): its own, and Increased Memory Limit kept once it has it."""
        o = self.options
        return Options(o.remove_extensions, o.increased_memory or self.increased_memory, o.icon)


def custom_identifier(typed, team):
    """An identifier typed for a custom App ID: letters, digits, '-' and '.',
    with the team appended as BariStore's own are (an App ID belongs to one
    team everywhere)."""
    i = typed.strip()
    ok = "." in i and not i.startswith(".") and not i.endswith(".") and ".." not in i and \
        all(c.isascii() and (c.isalnum() or c in ".-") for c in i)
    if not ok:
        raise InstallError("A custom App ID looks like com.example.app: letters, digits, '-' and dots.")
    full = new_identifier(i, team)
    if len(full) > 155:
        raise InstallError("That App ID is too long.")
    return full


def registry_path():
    return state.path("installed.json")


def installed():
    try:
        with open(registry_path(), "rb") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = []
    out = []
    for d in raw if isinstance(raw, list) else []:
        if isinstance(d, dict):
            out.append(Installed(**d))
    return out


def save_installed(entries):
    try:
        state.write_private(registry_path(), json.dumps([e.json() for e in entries], indent=2))
    except OSError:
        pass


def now():
    return int(time.time())


def new_identifier(original, team):
    return original if original.endswith("." + team) else "%s.%s" % (original, team)


def fresh_identifier(original, team, on_device):
    """"New App ID": the app's own identifier (when its App ID is left from an
    earlier install, that one is taken again), unless an app on the device is
    installed under it: then the first of `original`2, 3… that none is, so a
    new install never takes another app's place."""
    own = new_identifier(original, team)
    if own not in on_device:
        return own
    base = own.removesuffix("." + team)
    n = 2
    while "%s%d.%s" % (base, n, team) in on_device:
        n += 1
    return "%s%d.%s" % (base, n, team)


def device_ids(session):
    """The identifiers of the apps on the device."""
    return [a["CFBundleIdentifier"] for a in services.installed_apps(session)
            if isinstance(a.get("CFBundleIdentifier"), str)]


class Reuse:
    """App IDs chosen on the install sheet: `pick` the App ID the app takes
    (an app the device has under it is replaced), None a new one
    (`fresh_identifier`); `extensions`: extensions also take unused App IDs
    under the app's."""

    def __init__(self, pick=None, extensions=False):
        self.pick, self.extensions = pick, extensions


class Context:
    """What one install needs: the signed-in GrandSlam and account, the team,
    the device (udid, name, session), `ask(title, message, options)` for the
    user's choice (None: cancelled), the App ID choice, and on a refresh the
    app's identifier and its bundles' identifiers (`previous`)."""

    def __init__(self, gs, account, team, udid, device_name, session, ask, reuse=None, previous=None):
        self.gs, self.account, self.team = gs, account, team
        self.udid, self.device_name, self.session, self.ask = udid, device_name, session, ask
        self.reuse, self.previous = reuse or Reuse(), previous


class Shared:
    """What every app of one task shares, asked for once: the certificate,
    the team's App IDs (App IDs the task adds join them) and the device's
    apps (the device registered too)."""

    def __init__(self, cert, app_ids, on_device):
        self.cert, self.app_ids, self.on_device = cert, app_ids, on_device


def shared(portal, team, udid, device_name, session, ask):
    """The four requests behind Shared, at the same time."""
    with ThreadPoolExecutor(4) as pool:
        cert = pool.submit(certificate, portal, team, ask)
        device = pool.submit(portal.ensure_device, team, udid, device_name)
        app_ids = pool.submit(portal.app_ids, team)
        on_device = pool.submit(device_ids, session)
        device.result()
        return Shared(cert.result(), app_ids.result(), on_device.result())


def date(unix):
    return time.strftime("%Y-%m-%d", time.gmtime(unix))


def identifiers(apps, main, main_new, previous=None):
    """The identifier each app/extension bundle gets: the previous install's,
    else the original with the team appended; extensions stay under the app."""
    out = {}
    for b in apps:
        kept = (previous or {}).get(b.dir)
        if b.dir == main.dir:
            out[b.dir] = main_new
        elif kept and kept.startswith(main_new + "."):
            out[b.dir] = kept
        elif b.id.startswith(main.id + "."):
            out[b.dir] = "%s.%s" % (main_new, b.id[len(main.id) + 1:])
        else:
            out[b.dir] = "%s.%s" % (main_new, b.id.rsplit(".", 1)[-1] or "extension")
    return out


def fit_app_ids(ctx, apps, main, ids, sh, status):
    """Makes the App IDs fit a free team's 10: when more are needed than are
    left, App IDs of apps no longer on the device are reused (asking first).
    The app takes one whole; its extensions take unused App IDs under it when
    the settings allow, else new ones. A paid team has no such limit."""
    existing = sh.app_ids
    known = lambda i: any(a.identifier == i for a in existing)
    missing = lambda: sum(1 for i in ids.values() if not known(i))
    left = max(portal_mod.FREE_APP_IDS - len(existing), 0) if ctx.team.free else 1 << 30
    wants_extensions = ctx.reuse.extensions and len(apps) > 1
    if missing() <= left and not wants_extensions:
        return
    status("Looking for App IDs to reuse")
    in_use = lambda i: any(i == d or i.startswith(d + ".") for d in sh.on_device)
    taken = set(ids.values())
    free = [a for a in existing if not in_use(a.identifier) and a.identifier not in taken]
    nxt = min((a.expires for a in existing if a.expires > 0), default=None)

    def out_of_ids():
        when = " The next one frees up on %s." % date(nxt) if nxt else ""
        return InstallError("Not enough App IDs: this app needs %d, %d of %d are left.%s Remove extensions needs "
                            "fewer." % (missing(), left, portal_mod.FREE_APP_IDS, when))

    if missing() > left and not known(ids[main.dir]):
        if not free:
            raise out_of_ids()
        # Ask which App ID of an app that is gone the new one takes.
        labels = ["%s (%s)" % (a.name, a.identifier) for a in free]
        message = ("This app needs %d new App IDs; %d of %d are left. Reuse one of an app not on this device:"
                   % (missing(), left, portal_mod.FREE_APP_IDS))
        pick = ctx.ask("Not enough App IDs", message, labels + ["Cancel"])
        if pick not in labels:
            raise InstallError("Cancelled")
        chosen = free.pop(labels.index(pick))
        log("install: reusing App ID %s for %s" % (chosen.identifier, main.name))
        ids.clear()
        ids.update(identifiers(apps, main, chosen.identifier))
    if wants_extensions or missing() > left:
        main_new = ids[main.dir]
        for b in apps:
            if b.dir == main.dir or known(ids[b.dir]):
                continue
            at = next((i for i, a in enumerate(free) if a.identifier.startswith(main_new + ".")), None)
            if at is not None:
                pick = free.pop(at)
                log("install: reusing App ID %s for %s" % (pick.identifier, b.name))
                ids[b.dir] = pick.identifier
    if missing() > left:
        raise out_of_ids()


def certificate(portal, team, ask):
    """The signing certificate. When the Apple ID has no room for a new one,
    the user picks one to revoke: nothing is revoked without asking (a
    BariStore certificate this device cannot sign with is most likely
    BariStore's on another device with the same Apple ID)."""
    try:
        return portal.certificate(team)
    except portal_mod.PortalError as e:
        if e.code != portal_mod.CERTS_FULL:
            raise
    certs = portal.certificate_list(team)
    labels = ["Revoke %s%s (%s)" % (c.name, ", until %s" % date(c.expires) if c.expires else "", c.serial[-6:])
              for c in certs]
    another = any(c.name == portal_mod.MACHINE_NAME for c in certs)
    options = labels + ([IMPORT_INSTEAD] if another else []) + ["Cancel"]
    if another:
        message = ("No room for another certificate. BariStore's is another device's: revoking it stops that "
                   "device's apps. To share it, export it there (Certificates › Export) and import it here.")
    else:
        message = ("Your Apple ID has %d certificates, the most Apple allows. Revoke one? Its apps stop opening "
                   "until installed again." % len(certs))
    pick = ask("No room for a certificate", message, options)
    if pick == IMPORT_INSTEAD:
        raise InstallError("Nothing was revoked. Export the certificate on the other device and import it here "
                           "(Options › Apple ID › Certificates).")
    if pick not in labels:
        raise InstallError("Cancelled: no certificate was revoked.")
    c = certs[labels.index(pick)]
    log("install: revoking certificate %s (%s)" % (c.serial, c.name))
    portal.revoke(team, c.serial)
    return portal.certificate(team)


class Prepared:
    def __init__(self, path, size, main_id, expires, version, ids, increased_memory, cert_serial):
        self.path, self.size, self.main_id, self.expires, self.version = path, size, main_id, expires, version
        self.ids, self.increased_memory, self.cert_serial = ids, increased_memory, cert_serial


def _unix(v):
    if isinstance(v, datetime.datetime):
        return calendar.timegm(v.utctimetuple())
    return 0


INTERMEDIATES = ("AppleWWDRCAG3.cer", "AppleWWDRCAG4.cer", "AppleWWDRCAG5.cer", "AppleWWDRCAG6.cer",
                 "AppleWWDRCAG2.cer")
ROOTS = ("AppleRootCA.cer", "AppleRootCAG3.cer")


def _cert(name):
    return pkgutil.get_data(__package__, "certs/" + name)


def chain_for(leaf_info):
    """The leaf's Apple intermediate and root, from the ones BariStore knows."""
    for name in INTERMEDIATES:
        cert = _cert(name)
        try:
            info = der.cert_info(cert)
        except ValueError:
            continue
        if info.subject != leaf_info.issuer:
            continue
        chain = [cert]
        for root in ROOTS:
            r = _cert(root)
            if der.cert_info(r).subject == info.issuer:
                chain.append(r)
                break
        return chain
    raise InstallError("the certificate Apple issued chains to an Apple CA BariStore does not know")


def prepare_and_sign(ctx, holder, ipa_path, opts, status, progress):
    """Prepares App IDs/profiles and signs. First Apple is asked what every
    app needs (`holder[0]`, the task's Shared, unless it has it already),
    then the IPA is read; the profiles of an app and its extensions are asked
    for at the same time."""
    portal = portal_mod.Portal(ctx.gs, ctx.account)
    team = ctx.team.id
    if holder[0] is None:
        holder[0] = shared(portal, team, ctx.udid, ctx.device_name, ctx.session, ctx.ask)
    sh = holder[0]
    started = time.monotonic()
    status("Reading the app")
    shown = [-1]

    def reading(done, total):
        pct = done * 100 // max(total, 1)
        if pct != shown[0]:
            shown[0] = pct
            progress("Reading the app", pct)

    ipa = bundle.Ipa(ipa_path, reading)
    log("install: read in %.1f s" % (time.monotonic() - started))
    if opts.remove_extensions:
        log("install: removed %d extension files" % ipa.drop_extensions())
    main = ipa.main_app()
    if opts.icon:
        picture = icons.custom_icon(opts.icon)
        if picture is None:
            raise InstallError("The icon you chose is gone: choose it again.")
        try:
            bundle.replace_icon(ipa, main, picture)
        except ValueError as e:
            raise InstallError("the icon cannot be used: %s" % e)
    bundles = ipa.bundles()
    apps = sorted((b for b in bundles if b.kind != bundle.FRAMEWORK), key=lambda b: b.depth())
    if ctx.previous:
        main_new = ctx.previous[1].get(main.dir) or ctx.previous[0]
    else:
        main_new = ctx.reuse.pick or new_identifier(main.id, team)
    ids = identifiers(apps, main, main_new, ctx.previous[1] if ctx.previous else None)
    # A new App ID whose identifier exists: is an app installed under it?
    if not ctx.previous and not ctx.reuse.pick and any(a.identifier == main_new for a in sh.app_ids):
        fresh = fresh_identifier(main.id, team, sh.on_device)
        if fresh != main_new:
            log("install: an app on the device is installed under %s; %s gets %s" % (main_new, main.name, fresh))
            main_new = fresh
            ids = identifiers(apps, main, main_new)
    fit_app_ids(ctx, apps, main, ids, sh, status)
    cert = sh.cert
    leaf_info = der.cert_info(cert.der)
    common_name = der.name_value(leaf_info.subject, "2.5.4.3") or ""

    # App IDs: the ones the team has, new ones only for what is missing.
    app_ids = {}
    for b in apps:
        new_id = ids[b.dir]
        found = next((a for a in sh.app_ids if a.identifier == new_id), None)
        if found is None:
            status("New App ID for %s" % b.name)
            try:
                found = portal.add_app_id(team, new_id, b.name)
            except portal_mod.PortalError as e:
                if e.code == 9401 or "maximum" in e.message:
                    raise InstallError("Apple has no App ID left for %s (%s). Turning on Remove extensions needs "
                                       "fewer." % (b.name, e))
                if ctx.reuse.pick and b.dir == main.dir:
                    raise InstallError("Apple refused the App ID %s (%s). An App ID belongs to one developer "
                                       "everywhere: choose another." % (new_id, e))
                raise
            log("install: new App ID %s for %s" % (found.identifier, b.name))
            sh.app_ids.append(found)
        app_ids[b.dir] = found
    if ids[main.dir] not in sh.on_device:
        sh.on_device.append(ids[main.dir])
    status("Profile%s for %s" % ("" if len(apps) == 1 else "s", main.name))

    def profile_for(b):
        app_id = app_ids[b.dir]
        if opts.increased_memory and b.dir == main.dir:
            try:
                portal.add_increased_memory(team, app_id)
            except portal_mod.PortalError as e:
                log("install: increased memory refused: %s" % e)
        return portal.profile(team, app_id)

    with ThreadPoolExecutor(min(len(apps), 8)) as pool:
        answers = [f.result() for f in [pool.submit(profile_for, b) for b in apps]]
    plan_bundles, info_edits = {}, {}
    expires, increased_memory = None, False
    for b, profile in zip(apps, answers):
        new_id = ids[b.dir]
        p = bundle.profile_plist(profile)
        until = _unix(p.get("ExpirationDate"))
        if until:
            expires = until if expires is None else min(expires, until)
        entitlements = p.get("Entitlements")
        if not isinstance(entitlements, dict):
            raise InstallError("the profile has no entitlements")
        entitlements = dict(entitlements)
        if b.dir == main.dir:
            increased_memory = entitlements.get(INCREASED_MEMORY) is True
            if opts.increased_memory and not increased_memory:
                log("install: Apple's profile for %s has no Increased Memory Limit" % b.name)
        entitlements["application-identifier"] = "%s.%s" % (team, new_id)
        entitlements["com.apple.developer.team-identifier"] = team
        plan_bundles[b.dir] = bundle.Signing(new_id, profile, entitlements)
    plan = bundle.Plan(codesign.Identity(cert.der, chain_for(leaf_info), cert.key, team, common_name),
                       plan_bundles, info_edits)
    status("Signing")
    started = time.monotonic()
    packing = bundle.sign(ipa, plan, signed_path(),
                          lambda n, t: progress("Signing %d of %d" % (n, t), n * 100 // max(t, 1)))
    log("install: signed in %.1f s" % (time.monotonic() - started))
    status("Packing the app")
    size = ipa.write(packing)
    log("install: signed and packed in %.1f s" % (time.monotonic() - started))
    return Prepared(signed_path(), size, ids[main.dir], expires or 0, main.version, ids, increased_memory, cert.serial)


def signed_with(entry, cert, team):
    """Whether `entry` is signed with `cert`. Records from before cert_serial
    are when the certificate already existed at the install: BariStore signs
    only with the certificate of its own key, and a new key comes only with a
    reset, which also forgets the records."""
    if entry.cert_serial:
        return entry.cert_serial == cert.serial
    try:
        made = der.cert_info(cert.der).not_before
    except ValueError:
        made = 0
    return entry.team == team and 0 < made <= entry.installed_at


def refresh_profiles(portal, team, session, entries, sh, status):
    """The quick refresh, as AltStore and SideStore do it: an app on the
    device, signed with the certificate BariStore still signs with, only
    needs fresh profiles for its App IDs; misagent installs them and nothing
    is signed or uploaded. Every profile is asked for at the same time. Per
    app: ("ok", expires, cert serial) or ("full", why it needs a full
    refresh)."""
    cert, existing = sh.cert, sh.app_ids
    plans = []
    for e in entries:
        if not signed_with(e, cert, team):
            plans.append("it is signed with another certificate")
            continue
        wanted_ids = list(e.ids.values()) or [e.bundle_id]
        apps = []
        for i in wanted_ids:
            a = next((x for x in existing if x.identifier == i), None)
            if a is None:
                apps = "its App ID %s expired and is registered again" % i
                break
            apps.append(a)
        plans.append(apps)
    wanted = {a.id: a for p in plans if isinstance(p, list) for a in p}
    if not wanted:
        return [("ok", 0, cert.serial) if isinstance(p, list) else ("full", p) for p in plans]
    status("Getting %d new profile%s" % (len(wanted), "" if len(wanted) == 1 else "s"))

    def fetch(app):
        try:
            profile = portal.profile(team, app)
            p = bundle.profile_plist(profile)
        except (portal_mod.PortalError, bundle.BundleError) as e:
            return None, str(e)
        if not any(c == cert.der for c in p.get("DeveloperCertificates") or []):
            return None, "the new profile does not list the app's certificate"
        return (profile, _unix(p.get("ExpirationDate"))), None

    with ThreadPoolExecutor(min(len(wanted), 8)) as pool:
        profiles = dict(zip(wanted, pool.map(fetch, wanted.values())))
    status("Installing the new profiles")
    done = {}
    out = []
    for plan in plans:
        if not isinstance(plan, list):
            out.append(("full", plan))
            continue
        until, failed = None, None
        for app in plan:
            if app.id not in done:
                got, why = profiles[app.id]
                if got:
                    try:
                        services.install_profile(session, got[0])
                        done[app.id] = (got[1], None)
                    except (services.ServiceError, OSError, Exception) as e:
                        done[app.id] = (None, str(e))
                else:
                    done[app.id] = (None, why)
            t, why = done[app.id]
            if why:
                failed = why
            elif t:
                until = t if until is None else min(until, t)
        out.append(("full", failed) if failed else ("ok", until or 0, cert.serial))
    return out


def signed_path():
    """Where a task's signed IPA is written, to be sent from (one task at a
    time): removed once sent, a leftover removed with the others."""
    return state.path("signed.ipa")


def install_signed(session, signed, entry, status):
    """Installs the signed IPA, removes it, and remembers the app."""
    try:
        services.install(session, signed, status)
    finally:
        try:
            os.remove(signed)
        except OSError:
            pass
    entries = [e for e in installed() if e.bundle_id != entry.bundle_id]
    entry.installed_at = now()
    entries.append(entry)
    save_installed(entries)
