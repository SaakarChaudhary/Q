"""No email, real account, browser or employer is contacted."""
import base64, json, shutil, tempfile, sys
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch,Mock
from jarvis_work_audit import PLUGIN, load
from datetime import datetime,timezone
now=[1800000000]
def exercise(tmp):
    h=tmp/".hermes"
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    plugin=load("plugin",PLUGIN/"__init__.py")
    w=plugin.work
    def call(action,anchor="1",**kw):
        plugin.identity=lambda:("q","777",anchor)
        return json.loads(plugin.handle(dict(action=action,**kw)))
    def consent(res):
        with w.db() as c:
            assert w.operations.confirm(w,c,"q",res["show_exactly"],"99","approve")
        w.operations.process(w)
    # A named upload and an owner-selected Vault PDF are different sources.
    import hashlib
    fixture=b"%PDF-1.5"+b"sample"*20
    meta=dict(name="Saved.pdf",binding="a"*64,sha256=hashlib.sha256(fixture).hexdigest(),expires=now[0]+600)
    def receive_pdf(w,ref=None):
        return dict(status="ready",**meta,**({"pdf":base64.b64encode(fixture).decode()} if ref else {}))
    with patch.object(w.campaign,"vault_cv_request",side_effect=receive_pdf),patch.object(w.campaign,"current_cv",side_effect=AssertionError):
        ref=w.campaign.approved_cv(w,"vault")
        assert ref["source"]=="vault" and "pdf" not in ref
        assert w.campaign.cv_bytes(w,ref)==fixture and w.campaign.cv_still_enabled(w,ref)
        for changed in (dict(ref,sha256="b"*64),dict(ref,binding="b"*64),dict(ref,name="Another.pdf"),dict(ref,expires=now[0]-1)):
            try:w.campaign.cv_bytes(w,changed)
            except ValueError:pass
            else:raise AssertionError("Wrong grant accepted")
    with patch.object(w.campaign,"vault_cv_request",return_value={"status":"none"}),patch.object(w.campaign,"current_cv",side_effect=AssertionError):
        try:w.campaign.cv_bytes(w,ref)
        except ValueError:pass
        else:raise AssertionError("Revoked CV allowed")
        assert not w.campaign.cv_still_enabled(w,ref)
        try:w.campaign.approved_cv(w,"vault")
        except ValueError:pass
        else:raise AssertionError("Substitution allowed")
    print("PASS Vault PDF is bound to the selected file, expiry and authorization with no upload fallback")
    w.campaign.check_requested_document("Attach the CV from Vault",ref)
    w.campaign.check_requested_document("Use Approved.pdf (resume=uploaded), no Vault needed",dict(name="doc_abc_Approved.pdf"))
    for goal,wrong in (("Only attach my Vault CV",dict(name="Alternate.pdf")),
                       ("Only attach Named.pdf",dict(name="Other.pdf")),
                       ("Use resume=uploaded",ref)):
        try:w.campaign.check_requested_document(goal,wrong)
        except ValueError:pass
        else:raise AssertionError("CV source or filename silently changed")
    print("PASS Named upload, updated authorization and Vault-only instructions stay distinct")
    import subprocess
    upload=h/"profiles/q/cache/documents/Case_Resume.pdf"
    upload.parent.mkdir(parents=True,exist_ok=True)
    upload.write_bytes(fixture)
    with w.db():pass
    with patch.object(w.campaign,"current_cv",return_value=dict(file=str(upload))),patch.object(
            subprocess,"run",return_value=Obj(stdout=b"Data Engineer 2024 to present\nExpertise in SQL\n")) as pdf:
        context=w.campaign.application_context(w,"uploaded","Use Case_Resume.pdf for applications")
        assert context["document_check"]=="matched" and context["ledger_check"]=="complete"
        assert context["cv_source"]=="uploaded" and "Data Engineer" in context["matching_evidence"]
        assert str(upload) not in str(context) and str(fixture) not in str(context)
        pdf.side_effect=OSError()
        context=w.campaign.application_context(w,"uploaded","Use Case_Resume.pdf for applications")
        assert context["document_check"]=="matched" and context["extraction_check"]=="unavailable"
        stale=w.campaign.application_context(w,"uploaded","Use Previous_Resume.pdf for applications")
        assert stale["document_check"]=="unavailable" and not stale.get("matching_evidence")
    print("PASS Worker evidence distinguishes a verified upload from text extraction, prior ledger coverage and missing files")
    tenant='https://acme.wd3.myworkdayjobs.com'
    mail=Mock()
    def notice(name,body):
        return dict(sender=f'{name} <noreply@myworkday.com>',subject='Tasks Await You',
                    preview=dict(body=body),labelIds=['INBOX'])
    active=notice('Acme','Please log into your candidate account to view your tasks.')
    with patch.object(w.connected,'mailbox',return_value=(mail,'linked')):
        mail.run.return_value=dict(messages=[active])
        assert w.campaign.workday_account(w,tenant,'owner@example.org')=='prior_account'
        try:w.campaign.registration_check(w,tenant,'owner@example.org')
        except w.site.HumanStep as gate:assert gate.kind=='login' and 'second account' in str(gate)
        else:raise AssertionError('Repeated account creation was not stopped')
        mail.run.return_value=dict(messages=[notice('Different','Please log into your candidate account.'),
                dict(active,sender='Acme <other@unrelated.example>'),dict(active,labelIds=['TRASH'])])
        assert w.campaign.workday_account(w,tenant,'owner@example.org')=='no_match'
        mail.run.return_value=dict(messages=[notice('Acme','Thank you for applying.')])
        assert w.campaign.workday_account(w,tenant,'owner@example.org')=='prior_application'
        mail.run.return_value=dict(messages=[],nextPageToken='more')
        assert w.campaign.workday_account(w,tenant,'owner@example.org')=='incomplete'
    print('PASS Workday registration checks distinguish prior account, prior application, different tenant and partial inbox')
    vacancy=tenant+"/en-US/Jobs/job/City/Engineer_AP-42197"
    metadata={"@type":"JobPosting","title":"Engineer","identifier":{"value":"AP-42197"},
              "jobLocation":{"address":{"addressLocality":"City"}},"hiringOrganization":{"name":"Acme Subsidiary"}}
    filters=dict(cv_pdf=True,roles=["Engineer"],locations=["City"],required=[],exclude=[],forms=True,
                 account="owner@example.org",domains=["acme.wd3.myworkdayjobs.com"])
    with patch.object(w.site,"browser_page",return_value={"postings":[metadata]}),             patch.object(w.campaign,"workday_account",return_value="no_match"),             patch.object(w.site,"vault_request",return_value={"status":"none"}),             patch.object(w.site,"run",return_value={"gate":"signup_consent"}) as read,             patch.object(w.campaign,"broker",side_effect=AssertionError):
        assert w.campaign.listing(w,vacancy,"Acme",dict(filters,min_lpa=15,max_lpa=20)) is None
        assert not read.called
        try:w.campaign.listing(w,vacancy,"Acme",filters)
        except w.site.HumanStep as step:assert step.kind=="login" and "consent" in str(step)
        else:raise AssertionError("Missing consent hold")
        read.assert_called_once_with(w.ROOT,dict(url=vacancy+"/apply/autofillWithResume",public=True,account_check=True))
        read.side_effect=w.site.HumanStep(tenant,"challenge")
        report=w.campaign.handle(w,dict(action="job_access",url=vacancy,account=filters["account"]),None)
        assert report["read_only"] and report["account_screen"]=="challenge" and "human" in report["guidance"]
    print("PASS Incomplete Workday metadata permits a scoped account check only after eligibility, with no Vault write")
    def posting(site,req,body):
        assert req["method"]=="GET" and not body
        name=site[8:].split(".")[0]
        data=dict(title="Engineer",hiringOrganization=dict(name=name,sameAs=site),
            jobLocation=dict(address=dict(addressLocality="Paris")),description="Testing",
            validThrough=datetime.fromtimestamp(now[0]+86400,timezone.utc).isoformat())
        data["@type"]="JobPosting"
        page='<script type="application/ld+json">'+json.dumps(data)+'</script><a href="mailto:jobs@'+site[8:]+'">Apply</a>'
        if name=="portal":
            page=page.split("</script>")[0]+'</script><a href="/apply">Apply now</a><a href="/status">My applications</a>'
        return dict(status=200,body=base64.b64encode(page.encode()).decode())
    def stage(task,orgs):
        job=w.claim(task)
        assert job
        records=[dict(label=x,source=f"https://{x}.example/jobs",detail="Fixture") for x in orgs]
        w.finish(job,dict(state="watch",items=records,summary="fixture",signal="1",evidence="fixture"))
        now[0]+=2
        job=w.claim(task)
        def review(prompt):
            return dict(reviews=[dict(identity=x["identity"],detail="Verified fixture",state="eligible")
                        for x in json.loads(prompt.splitlines()[-1])["assigned"]])
        w.finish(job,w.shortlist.run(w,job,3,review))
    with patch.object(w.connected,"mailbox",return_value=("mock","fixture")),patch.object(w.site,"request",side_effect=posting),patch.object(w.connected,"send",return_value="sent-id") as send:
        args=dict(account="fixture@gmail.com",name="Fixture",message="Fixture only",resume="https://files.example/test",
                  roles=["Engineer"],locations=["Paris"],travel="Yes",relocation="No",target=3,domains=["alpha.example","beta.example"])
        res=call("job_profile",**args)
        assert res["state"]=="pending",res
        w.campaign.tick(w)
        assert not call("job_status")["profile"] and not send.called
        consent(res)
        with w.db() as c:
            for body in ("Find 3 jobs","Can you apply to 3 jobs?","Don't apply to 3 jobs","Apply to 3 jobs except Alpha"):
                w.campaign.intent(c,"2",body)
        assert "error" in call("job_start","2",target=3)
        print("PASS Owner preview, research-only and hypothetical requests cannot start applications")
        with w.db() as c:w.campaign.intent(c,"3","Please apply to 3 jobs")
        task=call("job_start","3",target=3)["id"]
        assert call("job_start","3",target=3)["duplicate"]
        with w.db() as c:
            w.campaign.intent(c,"910","apply to 1 jobs for me")
        transient=call("job_start","910",target=1)["id"]
        stage(transient,["offline"])
        with patch.object(w.campaign,"listing",side_effect=TimeoutError()) as offline:
            for n,delay in enumerate((60,300,900),1):
                w.campaign.tick(w)
                now[0]+=delay-1
                w.campaign.tick(w)
                assert offline.call_count==n
                now[0]+=1
            w.campaign.tick(w)
            w.campaign.tick(w)
            with w.db() as c:
                assert c.execute("SELECT stage FROM job_cases WHERE task=?",(transient,)).fetchone()[0]=="review"
                assert not c.execute("SELECT 1 FROM job_writes WHERE task=?",(transient,)).fetchone()
            assert offline.call_count==4 and not send.called
        print("PASS Transient listing errors back off, stop at four reads and never dispatch")
        stage(task,["alpha","unlisted","beta"])
        w.campaign.tick(w)
        w.operations.process(w)
        w.campaign.tick(w)
        w.operations.process(w)
        assert sorted(x.args[0]["to"] for x in send.call_args_list)==["jobs@alpha.example","jobs@beta.example"],call("job_status")
        assert call("get",id=task)["quantity"]["confirmed"]==0
        print("PASS Two simulated published addresses used once, third held, no false confirmations")
        messages=[dict(messageId=str(i),subject=s,sender="jobs@alpha.example",preview="",messageTimestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat())
                  for i,s in enumerate(("Application received","Complete your questionnaire","Interview invitation","Verification code","Not selected"))]
        messages.append(dict(messages[1],messageId="other",sender="jobs@unrelated.example"))
        mail=Mock()
        mail.run.return_value=dict(messages=messages)
        with patch.object(w.connected,"mailbox",return_value=(mail,"fixture")):
            events,coverage=w.campaign.responses(w)
            assert len(events)==3 and coverage=="ok"
            assert not w.campaign.responses(w)[0]
        assert {x["kind"] for x in call("job_status")["reply_signals"]}=={"acknowledgement","rejection","interview","screening"}
        print("PASS No duplicate reply notices, excluded unrelated senders and verification messages")
        finish=now[0]+30
        pages=[]
        late=dict(messages[2],messageId="later",messageTimestamp=datetime.fromtimestamp(finish+1,timezone.utc).isoformat())
        def inbox(acct,action,**opts):
            assert action=="FETCH_EMAILS" and opts["max_results"]==50 and not opts["include_payload"]
            n=int(opts.get("page_token","0"))
            pages.append((n,opts["query"]))
            if n<5:
                return dict(messages=[dict(messages[-1],messageId=f"noise-{n}-{i}") for i in range(50)],
                            **{("nextPageToken" if n%2 else "next_page_token"):str(n+1)})
            return dict(messages=[dict(messages[2],messageId="deep",sender="jobs@hr.alpha.example"),
                                  late,
                                  dict(messages[2],messageId="sent",labelIds=["SENT"]),
                                  dict(messages[2],messageId="similar",sender="jobs@notalpha.example")])
        now[0]=finish
        with patch.object(w.connected,"mailbox",return_value=(mail,"fixture")),patch.object(
                w.campaign,"urlsplit",wraps=w.campaign.urlsplit) as parse:
            mail.run.side_effect=inbox
            assert w.campaign.responses(w)==({},"partial")
            assert len(pages)==5 and parse.call_count==2
            w.close_db()
            now[0]+=3700
            with w.db() as c:
                assert c.execute("SELECT stamp FROM job_scans").fetchone()[0]==finish-30
            events,coverage=w.campaign.responses(w)
            assert coverage=="ok" and list(events)==[w.key(args["account"],"deep")]
            assert [n for n,q in pages]==list(range(6)) and len({q for n,q in pages})==1
            assert f"before:{finish+1} " in pages[0][1]
            with w.db() as c:
                assert c.execute("SELECT stamp FROM job_scans").fetchone()[0]==finish
                assert not c.execute("SELECT 1 FROM job_scan_pages").fetchone()
            mail.run.side_effect=None
            mail.run.return_value=dict(messages=[late])
            assert list(w.campaign.responses(w)[0])==[w.key(args["account"],"later")]
            assert "page_token" not in mail.run.call_args.kwargs
            now[0]+=10
            mail.run.side_effect=[dict(messages=[],nextPageToken=str(i)) for i in range(5)]
            assert w.campaign.responses(w)==({},"partial")
            query=mail.run.call_args.kwargs["query"]
            for error in (TimeoutError,ValueError):
                mail.run.side_effect=error
                try:w.campaign.responses(w)
                except error:pass
                else:raise AssertionError("Failed page marked complete")
                assert mail.run.call_args.kwargs["page_token"]=="4"
            now[0]+=10
            mail.run.side_effect=None
            mail.run.return_value=dict(messages=[],nextPageToken="loop")
            assert w.campaign.responses(w)==({},"partial")
            retry=mail.run.call_args_list[-2].kwargs
            assert retry["query"]==query and "page_token" not in retry
            with w.db() as c:
                assert c.execute("SELECT stamp FROM job_scans").fetchone()[0]==now[0]-20
            # Another scanner finishes this window before the older page returns.
            def concurrent(*args,**kwargs):
                assert f"before:{now[0]+1}" in kwargs['query'], "Loop excluded recent arrivals"
                mail.run.side_effect=None
                mail.run.return_value=dict(messages=[])
                assert w.campaign.responses(w)==({},"ok")
                return dict(messages=[],nextPageToken="stale")
            mail.run.side_effect=concurrent
            assert w.campaign.responses(w)==({},"partial")
            with w.db() as c:
                assert c.execute("SELECT stamp FROM job_scans").fetchone()[0]==now[0]
                assert not c.execute("SELECT 1 FROM job_scan_pages").fetchone()
        print("PASS Transient errors retain progress, expired and repeated tokens restart safely, stale scans cannot rewind")
        assert send.call_count==2
        print("PASS 250 unrelated messages, restart, fixed bounds, domain indexing and next-window delivery")
        res=call("job_profile",daily=True,target=2)
        consent(res)
        settings=call("job_status")["profile"]
        assert settings["travel"]=="Yes" and settings["relocation"]=="No"
        assert settings["roles"]==args["roles"] and settings["daily"] and settings["account"]==args["account"]
        now[0]+=86400
        w.campaign.tick(w)
        w.campaign.tick(w)
        with w.db() as c:
            tasks=c.execute("SELECT task FROM job_runs WHERE anchor LIKE 'daily:%'").fetchall()
            assert len(tasks)==1
        daily=tasks[0][0]
        stage(daily,["alpha","gamma"])
        assert [x["label"] for x in call("get",id=daily)["quantity"]["items"]]==["gamma"]
        assert not call("job_pause")["active"]
        now[0]+=86400
        w.campaign.tick(w)
        assert not w.due_work() and send.call_count==2
        print("PASS Settings retained, one daily run, historical dedupe and pause")
        opt_in=dict(args,domains=["portal.example"],forms=True,target=1,register=True)
        assert "error" in call("job_profile",**opt_in,verification_senders=["verify@other.example"])
        assert "error" in call("job_profile",**opt_in,verification_senders=["a@portal.example","b@portal.example"])
        sender="verify@portal.example"
        preview=call("job_profile",**opt_in,verification_senders=[sender])
        assert sender in preview["show_exactly"]
        consent(preview)
        with w.db() as c:w.campaign.intent(c,"4","apply to 1 jobs")
        portal_task=call("job_start","4",target=1)["id"]
        stage(portal_task,["portal"])
        with w.db() as c:
            candidate=c.execute("SELECT * FROM goal_items WHERE task=?",(portal_task,)).fetchone()
        profile=call("job_status")["profile"]
        seen=[]
        def fake_broker(site,action,**kw):
            if action=="registration_status":
                return {"paired":True,"existing":False}
            assert action=="approved_job"
            ticket=json.loads((tmp/kw["id"]).read_text())
            seen.append(ticket.get("sender"))
            assert not any(k in ticket for k in ("password","otp","code"))
            return {"status":"held"}
        with patch.object(w.campaign,"TICKETS",tmp),patch.object(w.campaign,"broker",side_effect=fake_broker):
            for domain in ("portal.example","sibling.portal.example"):
                origin="https://"+domain
                posting_data=dict(site=origin,links={"login":origin+"/login","signup":origin+"/signup"},expires=now[0]+300)
                if domain=="portal.example":
                    assert not w.campaign.enroll(w,candidate,posting_data,profile)
                else:
                    assert not w.campaign.enroll(w,dict(candidate,source=origin+"/jobs"),posting_data,profile)
            assert seen==[sender]
        print("PASS Explicit profile approval binds one verification sender to one employer site")
        page=dict(untrusted_page=dict(forms=[dict(method="post",action="https://portal.example/apply",
                                                    fields=["name","email","resume_url"])]))
        with patch.object(w.site,"inspect",side_effect=w.site.HumanStep("https://portal.example","challenge")) as blocked:
            w.campaign.tick(w)
            w.batches.reconnect(w)
            w.campaign.tick(w)
            assert blocked.call_count==1
            assert call("job_status")["cases"][0]["stage"]=="connection",call("job_status")["cases"]
            assert call("get",id=portal_task)["status"]=="waiting"
            assert any(i["item"]=="https://portal.example" for i in call("agenda")["needs_you"])
            with patch.object(w.site,"generation",return_value=99999):
                w.batches.reconnect(w)
        print("PASS Only the challenged application waits for reconnection")
        with patch.object(w.site,"inspect",return_value=page),patch.object(w.site,"run",
                side_effect=w.site.HumanStep("https://portal.example","challenge")) as blocked:
            w.campaign.tick(w)
            w.operations.process(w)
            w.campaign.tick(w)
            w.operations.process(w)
            assert blocked.call_count==1
            assert call("job_status")["cases"][0]["stage"]=="connection",call("job_status")["cases"]
            with w.db() as c:
                assert not c.execute("SELECT 1 FROM job_writes WHERE task=?",(portal_task,)).fetchone()
                assert not c.execute("SELECT 1 FROM goal_attempts WHERE task=?",(portal_task,)).fetchone()
            with patch.object(w.site,"generation",return_value=100000):
                w.batches.reconnect(w)
        print("PASS Pre-submit verification releases only the unspent slot and waits for new access")
        with patch.object(w.site,"inspect",return_value=page),patch.object(w.site,"run",side_effect=[w.site.Uncertain(),dict(verified=True)]) as submit:
            w.campaign.tick(w)
            w.operations.process(w)
            w.operations.process(w)
            assert submit.call_count==1 and submit.call_args.args[1]["verify_url"]=="https://portal.example/status",call("job_status")
            assert call("get",id=portal_task)["quantity"]["confirmed"]==0
            job={"id":portal_task,"expires":now[0]+3600,"details":dict(quantity=call("get",id=portal_task)["quantity"])}
            attempt=dict(label="portal",source=candidate["source"],account=profile["account"],message_id="receipt")
            mail_item=dict(sender="jobs@portal.example",messageId="receipt",subject="Application received",
                           messageText="Portal Engineer. Submission failed. Nothing was saved.",labelIds=["INBOX"],
                           messageTimestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat())
            with patch.object(w.connected,"read",return_value=[mail_item]):
                assert not w.goals.proof(w,job,dict(items=[attempt]))
                mail_item["messageText"]="Thank you for applying at Portal for Accountant."
                assert not w.goals.proof(w,job,dict(items=[attempt]))
                mail_item["messageText"]="Thank you for applying at Portal for Engineer."
                proofs=w.goals.proof(w,job,dict(items=[attempt]))
                assert len(proofs)==1
                with w.db() as c:
                    c.execute("SAVEPOINT mail_proof")
                    row=c.execute("SELECT * FROM work WHERE id=?",(portal_task,)).fetchone()
                    w.goals.progress(c,w,row,{},proofs,now[0])
                    updated=c.execute("""SELECT a.state,s.due,t.state,a.receipt FROM approvals a
                        JOIN site_checks s ON a.id=s.approval JOIN goal_attempts t ON a.id=t.approval
                        WHERE t.task=?""",(portal_task,)).fetchone()
                    assert tuple(updated)==("verified",None,"confirmed","gmail:receipt")
                    c.execute("ROLLBACK TO mail_proof")
            print("PASS Recovery rejects contradictory and wrong-role mail even from the matching employer")
            now[0]+=61
            w.resume.reconcile(w)
            w.resume.reconcile(w)
            assert submit.call_count==2 and submit.call_args.args[1]["receipt_only"]
            assert submit.call_args.args[1]["application_account"]==profile["account"]
            assert submit.call_args.args[1]["application"]=="Engineer" and "post" not in submit.call_args.args[1]
        assert call("get",id=portal_task)["quantity"]["confirmed"]==1
        print("PASS Same-site form uses separate receipt verification, no second dispatch")
        now[0]+=86400
        consent(call("job_profile",published=True,daily=True,target=2))
        w.campaign.tick(w)
        daily=next(r["id"] for r in call("list") if r["status"]=="waiting")
        stage(daily,["delta","epsilon"])
        w.campaign.tick(w)
        call("job_pause")
        w.operations.process(w)
        assert send.call_count==2
        print("PASS Pause revokes application jobs already queued")

        # A real cycle through all layers except external transports and the model.
        now[0]+=86400
        consent(call("job_profile",**dict(args,domains=[],published=True,target=100,daily=True)))
        w.campaign.tick(w)
        daily=next(r["id"] for r in call("list") if r["status"]=="waiting")
        firms=[f"example{i}" for i in range(100)]
        before=send.call_count
        stage(daily,firms)
        for _ in range(6):
            now[0]+=5
            job=w.claim(daily)
            def review_chunk(prompt):
                return dict(reviews=[dict(identity=x["identity"],detail="Checked fixture",state="eligible")
                                     for x in json.loads(prompt.splitlines()[-1])["assigned"]])
            w.finish(job,w.shortlist.run(w,job,3,review_chunk))
        for _ in range(36):
            now[0]+=30
            w.campaign.tick(w)
            w.operations.process(w)
        addresses=[x.args[0]["to"] for x in send.call_args_list[before:]]
        assert len(addresses)==len(set(addresses))==100,len(addresses)
        assert call("get",id=daily)["quantity"]["confirmed"]==0
        print("PASS Full 100-employer run reserves and dispatches 100 unique simulated actions")
        now[0]+=3600
        receipts=[dict(sender=f"jobs@{x}.example",messageId=x,subject="Application received",
                    messageText=f"Thank you for applying at {x}",labelIds=["INBOX"],
                    messageTimestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat()) for x in firms]
        def fetch(slug,requests):
            assert slug=="GOOGLESUPER_FETCH_EMAILS"
            unrelated=dict(receipts[0],messageId="outsider",sender="jobs@unrelated.example")
            data=(dict(messages=[receipts[49],unrelated,*receipts[50:]]) if requests[0][1].get("page_token")=="next" else
                  dict(messages=receipts[:50],nextPageToken="next"))
            return dict(results=[dict(response=dict(data=data,successful=True))])
        mail.multi.side_effect=fetch
        by_id={m["messageId"]:m for m in receipts}
        with patch.object(w.connected,"mailbox",return_value=(mail,"fixture")),patch.object(
             w.connected,"read",side_effect=lambda client,a,mid,thread:[by_id[mid]]):
            job=w.claim(daily)
            report={}
            def stuck(slug,requests):
                return fetch(slug,[("fixture",{})])
            with patch.object(mail,"multi",side_effect=stuck) as repeated:
                partial=w.goals.find_confirmations(w,job,report)
                assert repeated.call_count==2 and len(partial)==50 and report["obstacle"]
            print("PASS Repeated cursor stops pagination, retains verified candidates and reports partial coverage")
            matched=w.goals.find_confirmations(w,job)
            assert len(matched)==100 and len(set(x["message_id"] for x in matched))==100
            result=dict(items=matched,state="watch",summary="Audited",signal="pass",evidence="fixture")
            verified=w.goals.proof(w,job,result)
            w.finish(job,result,proofs=verified)
        assert call("get",id=daily)["quantity"]["confirmed"]==100,(len(matched),len(verified))
        assert w.claim(daily) is None and call("get",id=daily)["status"]=="completed"
        print("PASS Full 100-employer run verifies both pages and closes without an extra send")
        call("job_pause")
        now[0]+=86400
        paused=call("job_status")
        assert not paused["profile"] and paused["saved"]["locations"]==["Paris"],"Paused profile lost its criteria"
        draft=call("job_profile",start_now=True,target=4)
        assert "Start once" in draft["show_exactly"] and "No automatic sends" in draft["show_exactly"]
        w.campaign.tick(w)
        assert not w.due_work()
        consent(draft)
        w.campaign.tick(w)
        w.campaign.tick(w)
        once=w.due_work()
        assert len(once)==1 and call("get",id=once[0])["quantity"]["target"]==4
        assert not call("job_status")["profile"]["daily"]
        call("job_pause")
        now[0]+=86400
        w.campaign.tick(w)
        assert not w.due_work()
        print("PASS Pause preserves preferences without permissions, one approval starts one search")
        # A single owner-approved search can span employer domains that were unknown at setup.
        config=dict(args,domains=[],daily=False,start_now=True,forms=True,register=True,
                    discover_employers=True,signup_email=True,target=2)
        setup=call("job_profile",**config)
        assert "newly discovered" in setup["show_exactly"] and "authenticated email" in setup["show_exactly"]
        assert call("job_status")["profile"] is None
        consent(setup)
        w.campaign.tick(w)
        t=next(x["id"] for x in call("list") if x["status"]=="waiting")
        stage(t,["apollo","unlinked"])
        settings=call("job_status")["profile"]
        def careers(site,req,body):
            url=req["url"]
            assert req["method"]=="GET" and not body
            name="apollo" if "apollo." in site else "unlinked"
            if url.endswith("/jobs"):
                org=dict(name=name,url="https://"+name+".example/")
                job={"@type":"JobPosting","hiringOrganization":org,"title":"Engineer",
                     "jobLocation":{"address":{"addressLocality":"Paris"}},
                     "validThrough":datetime.fromtimestamp(now[0]+3600,timezone.utc).isoformat()}
                page='<script type="application/ld+json">'+json.dumps(job)+'</script><a href="/apply">Apply online</a>'
            elif url.endswith("/apply"):
                page='<a href="/register">Create an account</a><a href="/login">Sign in</a><a href="/applications">My applications</a>'
            elif url.endswith("/careers"):
                page='<a href="/jobs">Current vacancy</a><a href="https://apollo.wd3.myworkdayjobs.com/jobs">Application</a>'
            else:
                page='<a href="/careers">Careers</a>' if name=="apollo" else '<p>Home</p>'
            return dict(status=200,body=base64.b64encode(page.encode()).decode())
        tickets=[]
        def accepted(site,action,**kw):
            assert site=="https://apollo.example"
            if action=="registration_status":return dict(paired=True,existing=False)
            ticket=json.loads((tmp/kw["id"]).read_text())
            assert ticket["signup_email"] and "sender" not in ticket
            assert ticket["signup"]==site+"/register" and ticket["login"]==site+"/login"
            tickets.append(ticket["id"])
            return dict(status="verified",state={"cookies":[]},binding="a"*32)
        entered=[]
        def inspect(_,url):
            assert url=="https://apollo.example/apply"
            entered.append(url)
            if len(entered)==1:raise w.site.HumanStep("https://apollo.example","login")
            return dict(untrusted_page=dict(forms=[dict(method="post",action=url,fields=["fullName","emailAddress","cvLink"])]))
        if sys.platform.startswith("linux"):
            assert w.campaign.registrable("apollo.example") and not w.campaign.registrable("co.uk")
            assert not w.campaign.registrable("apollo.trap.example")
        with patch.object(w.campaign,"registrable",side_effect=lambda d:d in ("apollo.example","unlinked.example")), \
             patch.object(w.site,"request",side_effect=careers),patch.object(w.site,"inspect",side_effect=inspect), \
             patch.object(w.site,"write_state") as saved,patch.object(w.campaign,"TICKETS",tmp), \
             patch.object(w.campaign,"broker",side_effect=accepted):
            ats=w.campaign.listing(w,"https://apollo.wd3.myworkdayjobs.com/jobs","apollo",settings)
            assert ats["portal_allowed"]
            try:w.campaign.listing(w,"https://other.wd3.myworkdayjobs.com/jobs","unlinked",settings)
            except ValueError:pass
            else:raise AssertionError("Unlinked tenant trusted")
            w.campaign.tick(w)
            w.campaign.tick(w)
            assert len(tickets)==1 and saved.call_count==1 and not (tmp/tickets[0]).exists()
            cases=call("job_status")["cases"]
            registered=call("job_status")["registrations"]
            assert len(registered)==1 and registered[0]["state"]=="verified"
            assert {case["stage"] for case in cases}=={"ready","review"},cases
            assert [x["employer"] for x in cases if x["stage"]=="ready"]==["apollo"]
            print("PASS Only independently linked employer sites qualify, including a dedicated hosted tenant")
            print("PASS One profile starts one new-site signup, discovers the application links and stores one session")
            call("job_pause")
            assert not set(("discover_employers","signup_email","register","forms")).intersection(call("job_status")["saved"])
            print("PASS Pause clears new-site registration and sender matching permissions")
        folder=h/"profiles/q/cache/documents"
        folder.mkdir(parents=True,exist_ok=True)
        cv=folder/"Fixture_Resume.pdf"
        cv.write_bytes(b"%PDF-1.5\n"+b"Fixture only "*8+b"%%EOF")
        opts=dict(args,resume="uploaded",domains=["sample.example"],target=1)
        with patch.object(w.campaign,"current_cv",return_value={"file":str(cv)}):
            limited=call("job_profile",**opts,forms=True)
            assert "No application emails" in limited["show_exactly"]
            consent(limited)
            assert call("job_status")["profile"]["email_cv"] is False
            now[0]+=86400
            with w.db() as c:w.campaign.intent(c,"982","apply to 1 jobs")
            paused=call("job_start","982",target=1)["id"]
            stage(paused,["sample"])
            address="https://sample.example"
            with patch.object(w.site,"browser_page",side_effect=w.site.HumanStep(address,"challenge")) as public:
                w.campaign.tick(w)
                w.campaign.tick(w)
                assert public.call_count==1 and call("job_status")["cases"][0]["stage"]=="connection"
                with patch.object(w.site,"generation",return_value=111000):
                    w.batches.reconnect(w)
                    with patch.object(w.site,"inspect",return_value={"untrusted_page":{"postings":[]}}) as private:
                        w.campaign.tick(w)
                        private.assert_called_once_with(w,address+"/jobs",job_listing=True)
                assert public.call_count==1
                with w.db() as c:
                    assert not c.execute("SELECT 1 FROM job_writes WHERE task=?",(paused,)).fetchone()
                    assert not c.execute("SELECT 1 FROM approvals WHERE task=? AND state='ready'",(paused,)).fetchone()
            print("PASS Listing challenge resumes on its approved host and rechecks eligibility before any write")
            call("job_pause")
            preview=call("job_profile",**opts,published=True)
            assert "attached PDF" in preview["show_exactly"] and cv.name in preview["show_exactly"]
            consent(preview)
            now[0]+=86400
            with w.db() as c:w.campaign.intent(c,"984","apply to 1 jobs")
            task=call("job_start","984",target=1)["id"]
            stage(task,["sample"])
            post=dict(links=dict(email="jobs@sample.example"),domain="sample.example",title="Engineer",expires=now[0]+3600)
            with patch.object(w.campaign,"listing",return_value=post):
                w.campaign.tick(w)
            with w.db() as c:
                payload=json.loads(c.execute("select payload from approvals where task=? and state='ready'",(task,)).fetchone()[0])
            assert payload["cv_pdf"]["name"]==cv.name and "uploaded" not in payload["body"]
            call("job_pause")
            print("PASS Form-only approval never enables email. A new published-email preview binds one PDF")
        with patch.object(w.campaign,"current_cv",return_value={"file":str(cv)}):
            proposal=call("job_profile",account="fixture@gmail.com",resume="uploaded",name="Fixture",
                forms=True,published=True,discover_employers=True,daily=True,start_now=True,target=40,
                roles=["Engineer"],locations=["Example City, State, India","Remote, India (fully remote only)"],
                instructions="Verify all qualifications. "*42,
                skills="Verified experience "*10,work_mode="A valid location restriction "*6,
                required=["Annual compensation must be posted at ₹15–20 lakh. Skip estimated pay."],
                exclude=["Another employer ("+"separate application "*5+")"])
            assert "show_exactly" in proposal,proposal
            body=proposal["show_exactly"]
            assert "₹15–20 LPA" in body and cv.name in body
            assert "15 minutes" not in body
            with w.db() as c:
                c.execute("UPDATE approvals SET state='expired' WHERE id=?",(proposal["id"],))
            previous=body
            proposal=call("job_renew")
            body=proposal["show_exactly"]
            assert body!=previous and "₹15–20 LPA" in body
            with w.db() as c:
                assert not w.operations.confirm(w,c,'q',previous,"981","approve")
            now[0]+=1801
            print("PASS Expired profiles are renewed only as fresh previews, and a delayed reply remains usable")
            assert call("job_status")["profile"] is None
            src=Obj(platform=Obj(value="telegram"),profile="q",chat_type="dm",user_id="777",chat_id="777",is_bot=False)
            tg=Obj(source=src,internal=False,message_id="982",reply_to_message_id="981",reply_to_is_own_message=False,
                   reply_to_text=body,text="yes",raw_message=Obj(get_bot=lambda:Obj(id=81),
                   reply_to_message=Obj(message_id=981,from_user=Obj(id=20),text=body)))
            gateway=Obj(_is_user_authorized_for_source=lambda *a,**k:True)
            with patch("subprocess.run") as kick:
                assert not plugin.incoming(tg,gateway)
                assert not kick.called
                tg.raw_message.reply_to_message.from_user.id=81
                assert plugin.incoming(tg,gateway)["action"]=="skip"
                kick.assert_called_once()
            w.operations.process(w)
            profile=call("job_status")["profile"]
            assert profile["daily"] and not profile["start_now"] and not profile["required"]
            assert profile["review_rules"] and profile["min_lpa"]==15 and profile["max_lpa"]==20
            with w.db() as c:
                count=c.execute("select count(*) from job_runs").fetchone()[0]
            now[0]+=86400
            w.campaign.start_scheduled(w)
            w.campaign.start_scheduled(w)
            with w.db() as c:
                assert c.execute("select count(*) from job_runs").fetchone()[0]==count+1
                assert c.execute("select target from goals join job_runs using(task) where profile=?",(proposal["id"],)).fetchone()[0]==40
            print("PASS Chat profile without a note, verified yes reply, one daily run and no double start")
            def matches(lo,hi,period="YEAR",currency="INR"):
                return w.campaign.pay_matches(dict(baseSalary=dict(currency=currency,value=dict(
                    minValue=lo,maxValue=hi,unitText=period))),profile)
            assert matches(1500000,2000000) and matches(125000,150000,"MONTH")
            assert not matches(1400000,1700000) and not matches(1700000,2100000)
            assert not matches(1500000,1600000,"YEAR","USD") and not w.campaign.pay_matches({},profile)
            assert w.campaign.location_matches(dict(jobLocation=dict(address=dict(addressLocality="Example City",
                addressCountry="IN"))),profile["locations"])
            remote=dict(jobLocationType="TELECOMMUTE",applicantLocationRequirements={"name":"India"})
            assert w.campaign.location_matches(remote,profile["locations"])
            assert not w.campaign.location_matches(dict(jobLocationType="TELECOMMUTE"),profile["locations"])
            assert not w.campaign.location_matches(dict(remote,applicantLocationRequirements={"name":"Spain"}),profile["locations"])
            call("job_pause")
            print("PASS Employer pay and location filters fail closed on missing, ambiguous and out-of-range data")
with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("time.time",side_effect=lambda:now[0]),patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(d))
