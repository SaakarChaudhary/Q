"""Synthetic checks only. No browser, account, network, or user files."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

PLUGIN=Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work"


def load(name):
    spec=importlib.util.spec_from_file_location(name,PLUGIN/(name+".py"))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with patch.dict(sys.modules,{"playwright":Mock(),"playwright.sync_api":Mock()}):
    worker=load("page_worker")
host=load("site")
PDF=b"%PDF-1.4 synthetic"
SPEC=dict(application="Designer",public=True,url="https://example.test/job",post="https://example.test/send",
          expected="Application delivered",unsupported_skills=["AWS","C++","Power BI"],values={"skills":"Python"})


def row(value,name="skills",**kwargs):
    return dict(dict(value=value,name=name,label="",editable=True,required=False),**kwargs)


class Truth(unittest.TestCase):
    def test_hold(self):
        for source,target in [
            (row("Python, AWS",editable=False),"Python"),
            (row("Python, AWS, SQL"),"Python"),
            (row("Python, AWS"),"Python, AWS"),
            (row("AWS",required=True),""),
            (row("Used AWS daily"),""),
            (row("Python; Power  BI"),"Python; Power BI"),
            (row("3","yearsOfAWSExperience"),"3"),
            (row("","q",label="Hands-on experience with AWS?"),"Yes"),
            (row("1","q",selected="C++"),"1"),
            (row("AWS","",editable=False),None),
            (row("4","experience",editable=False),None),
            (row("Python","skills",label="Hands-on AWS?"),"Python"),
        ]:
            with self.subTest(source=source),self.assertRaisesRegex(worker.Pause,"manual"):
                form=Mock()
                form.evaluate.return_value=[source]
                values={} if target is None else {source["name"]:target}
                worker.check_answers(form,SPEC,values,before_fill=True)

    def test_profile_and_duplicate_controls(self):
        form=Mock()
        spec=dict(profile={"unsupported_skills":["AWS"]})
        for rows in ([row("Python, AWS"),row("Python")],[row("Remove AWS ×","",editable=False)]):
            form.evaluate.return_value=rows
            with self.assertRaises(worker.Pause):
                worker.check_answers(form,spec,SPEC["values"],before_fill=True)
        with self.assertRaises(worker.Pause):
            worker.check_answers(form,dict(unsupported_skills="AWS"),SPEC["values"])

    def test_safe(self):
        for source,target in [(row("Python; aws\nC++"),"Python"),(row("AWS"),""),
                              (row("JavaScript, Drawstring"),"JavaScript, Drawstring"),
                              (row("No","q",label="Have you used AWS?"),"No")]:
            form=Mock()
            form.evaluate.return_value=[source]
            worker.check_answers(form,dict(SPEC,unsupported_skills=SPEC["unsupported_skills"]+["Java"]),
                                 {source["name"]:target},before_fill=True)

    def test_prepare_and_late_autofill(self):
        page=Mock(url=SPEC["url"])
        form=Mock()
        frame=Mock()
        field=Mock()
        upload=Mock()
        form.locator.side_effect=lambda css: upload if css=="input[type=file]" else (
            field if css.startswith('[name=') else Mock(count=lambda:0))
        field.count.return_value=1
        field.first.evaluate.return_value="text"
        answer=row("")
        upload.set_input_files.side_effect=lambda data:answer.update(value="Python, AWS")
        field.fill.side_effect=lambda value:answer.update(value=value)
        field.input_value.side_effect=lambda:answer["value"]
        def evaluate(script,*args):
            if script==worker.FORM_ANSWERS:return [answer]
            if "JSON.stringify" in script:return "stable"
            if args:self.assertEqual(args[0]["filename"],"Resume.pdf")
            return True
        form.evaluate.side_effect=evaluate
        spec=dict(SPEC,pdf_field="resume",pdf_bytes=base64.b64encode(PDF).decode())
        meta=dict(method="post",action=spec["post"],overflow=False,controls=[],fields=["skills"],
                  enctype="multipart/form-data",files=[dict(name="resume",multiple=False)],
                  buttons=[dict(label="Submit",override=False,disabled=False)])
        with patch.object(worker,"check_page",return_value="Designer"),patch.object(
                worker,"forms",return_value=[(frame,form,meta)]),patch.object(
                worker.time,"monotonic",side_effect=range(60)):
            result=worker.prepare(page,spec,None,worker.ACK,[False])
            self.assertEqual(result[-1],SPEC["values"])
            field.fill.assert_called_once_with("Python")
            upload.set_input_files.assert_called_once_with(dict(name="Resume.pdf",mimeType="application/pdf",buffer=PDF))
            answer.update(value="Python, AWS")
            with self.assertRaises(worker.Pause):
                worker.recheck(page,form,spec,None,result[-1],True)

    def test_broker_filename(self):
        headers={"content-type":"multipart/form-data; boundary=synthetic"}
        spec=dict(values={},pdf_field="resume",pdf_sha256=hashlib.sha256(PDF).hexdigest())
        for filename in ("Resume.pdf","local_draft_v9.pdf","../Resume.pdf"):
            body=(f'--synthetic\r\nContent-Disposition: form-data; name="resume"; filename="{filename}"\r\n'
                  'Content-Type: application/pdf\r\n\r\n').encode()+PDF+b"\r\n--synthetic--\r\n"
            self.assertEqual(host.matches_pdf(body,headers,spec),filename=="Resume.pdf")


if __name__=="__main__":
    unittest.main()
