"""Site verification checkpoints for Q. Waking a task never authorizes a write."""
import json
import time


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS site_pauses(
      task TEXT, revision INTEGER, site TEXT, reason TEXT, generation INTEGER, paused INTEGER, resumed INTEGER,
      PRIMARY KEY(task,revision,site));
    CREATE TABLE IF NOT EXISTS site_checks(
      approval TEXT PRIMARY KEY, generation INTEGER, attempts INTEGER, due INTEGER);
    """)


def pause(w,c,task,revision,step,now,claim=None):
    if step.kind not in ("login","challenge"):
        return False
    row=c.execute("SELECT * FROM work WHERE id=? AND revision=? AND origin='q' AND status IN ('waiting','running')",
                  (task,revision)).fetchone()
    if not row or (claim and row["claim"]!=claim) or (row["expires"] and now>=row["expires"]):
        return False
    site=step.site
    generation=w.site.generation(w.ROOT,site)
    old=c.execute("SELECT generation FROM site_pauses WHERE task=? AND revision=? AND site=?",
                  (task,revision,site)).fetchone()
    c.execute("INSERT OR REPLACE INTO site_pauses VALUES(?,?,?,?,?,?,NULL)",
              (task,revision,site,step.kind,generation,now))
    summary=f"{row['title']}\n{step}\nI saved your progress. I’ll check again when access is restored. No form was submitted."
    c.execute("""UPDATE work SET status='blocked',claim=NULL,lease=NULL,due=NULL,changed=?,summary=? WHERE id=?""",
              (now,summary,task))
    c.execute("UPDATE plans SET decision='Waiting for site verification' WHERE task=?",(task,))
    c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,revision,"site_pause",w.key(site,generation),now))
    if not old or old["generation"]!=generation:
        if not w.component("handoff").request(w,c,site,now,task=task):
            w.operations.notice(w,c,"q",summary,now,task=task)
    return True


def resume_connected(w):
    now=int(time.time())
    w.site.prune(w.ROOT)
    w.component("handoff").sweep(w)
    with w.db() as c:
        waiting=c.execute("""SELECT DISTINCT p.site,p.generation FROM site_pauses p JOIN work w
           ON p.task=w.id AND p.revision=w.revision WHERE p.resumed IS NULL AND w.status='blocked'
           AND p.reason='login' AND (w.expires IS NULL OR w.expires>?)""",(now,)).fetchall()
    for pending in waiting:
        if w.site.generation(w.ROOT,pending["site"])<=pending["generation"]:
            w.site.connect(w.ROOT,pending["site"],force=True)
    with w.db() as c:
        rows=c.execute("""SELECT p.*,w.expires FROM site_pauses p JOIN work w ON p.task=w.id AND p.revision=w.revision
           WHERE p.resumed IS NULL AND w.status='blocked'""").fetchall()
        for r in rows:
            expired=r["expires"] and now>=r["expires"]
            if not expired and w.site.generation(w.ROOT,r["site"])<=r["generation"]:
                continue
            c.execute("UPDATE site_pauses SET resumed=? WHERE task=? AND revision=? AND site=?",
                      (now,r["task"],r["revision"],r["site"]))
            # At expiry the runner finalizes the shortfall locally before any external read.
            c.execute("UPDATE work SET status='waiting',due=?,changed=?,failures=0 WHERE id=?",
                      (now,now,r["task"]))
            c.execute("UPDATE plans SET decision=? WHERE task=?",
                      ("Deadline reached" if expired else "Recheck site after owner sign-in",r["task"]))
            c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",
                      (r["task"],r["revision"],"site_resume",w.key(r["site"],now),now))


def reconcile(w):
    """After a lost response only re-read the destination. Never repeat the form POST."""
    now=int(time.time())
    with w.db() as c:
        rows=c.execute("""SELECT a.*,s.generation,s.attempts FROM site_checks s JOIN approvals a
            ON a.id=s.approval WHERE a.state='uncertain' AND s.attempts<6 AND s.due<=?
            AND a.changed>=? ORDER BY s.due LIMIT 2""",(now,now-86400)).fetchall()
    for row in rows:
        with w.db() as c:
            if row["task"] and not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=?
                     AND status IN ('waiting','blocked') AND (expires IS NULL OR expires>?)""",(row["task"],row["revision"],now)).fetchone():
                continue
            if not c.execute("UPDATE site_checks SET attempts=attempts+1,due=? WHERE approval=? AND due<=?",
                             (now+60*2**row["attempts"],row["id"],now)).rowcount:
                continue
        try:
            payload=json.loads(row["payload"])
            portal=payload["action"]=="job_portal"
            upload=payload["action"]=="web_form" and bool(payload.get("cv_pdf"))
            a=payload["spec"] if portal else payload
            spec=dict(url=a["verify_url"],verify_url=a["verify_url"],expected=a["expected"],public=portal and payload.get("public",False),
                      receipt_only=True,generation=row["generation"])
            if upload:
                spec.update(application=a["title"],application_account=a["account"],public=not a.get("connected"),
                            inline=a["url"]==a["verify_url"])
            if portal:
                spec.update(application=payload["title"],application_account=payload["account"],
                            inline=bool(payload.get("inline")))
            if w.site.run(w.ROOT,spec).get("verified") is not True:
                continue
        except (ValueError,RuntimeError,OSError,KeyError,TypeError):
            continue
        with w.db() as c:
            if row["task"] and not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=?
                     AND status IN ('waiting','blocked') AND (expires IS NULL OR expires>?)""",
                     (row["task"],row["revision"],time.time())).fetchone():
                continue
            if portal and not w.campaign.live(c,row["task"],int(time.time())):
                continue
            receipt=(w.key(a["verify_url"],a["expected"],payload["employer"]) if portal
                     else w.key(row["id"],a["verify_url"],a["expected"]))
            if not c.execute("UPDATE approvals SET state='verified',receipt=?,changed=? WHERE id=? AND state='uncertain'",
                             (receipt,now,row["id"])).rowcount:
                continue
            c.execute("UPDATE site_checks SET due=NULL WHERE approval=?",(row["id"],))
            if portal or upload:
                w.goals.settle(c,w,row,"verified",receipt,int(time.time()))
                continue
            if row["task"]:
                c.execute("""UPDATE work SET status='waiting',due=?,changed=? WHERE id=? AND revision=?
                          AND status='blocked' AND expires>?""",(now,now,row["task"],row["revision"],now))
            w.operations.notice(w,c,"q","I found the site’s confirmation on a fresh check. I didn’t resubmit the form.",now,task=row["task"])
