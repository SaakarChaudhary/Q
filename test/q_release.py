"""Exercise only the selected release code, never real owner state or transports."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import argparse
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile

base=Path(__file__).resolve().parents[1]
runtime=("music_control","background_sync","followups","quick_reads","quotes","source_checks","draft_consent","rapid","personal_tasks","task_mcp","performance","work_memory","desktop","learned_routes","browser_session","space_entries","sources","judgment","owner_profile","cv_facts","role_fit","turn_guard","quick_math","audience","initiative","journey","plus_one","flight_follow","access","coach","handoff","x_access","reporting","authoring","watch_events","verified_outcomes","upcoming","phone","project_memory","follow_through","subscription_sync","next_step","space_links","discovery","continuity","conversation","execution","voice","cron_guard","careers_reader","recall","adaptive","batches","campaign","shortlist","work","goals","runner","operations","planner",
         "space_flow","space_design","spaces","widgets","computer","computer_guest","site","page_worker","coord","opportunities","connected","google_super","app_connections","tool_selection","resume","outcomes")
fixtures=("q_music","q_research_runtime","q_google_cache","q_personal_tasks","q_personal_bulk","q_performance","q_work_memory","q_desktop","q_session","q_space_entries","q_source_memory","q_judgment","q_owner_profile","q_cv_facts","q_role_fit","q_form_truth","q_live_fix","q_status_fix","q_uncertainty","q_audience","q_quick_math","q_file_status","q_live_actions","q_joint","q_liverank","q_extend","q_tone","q_resolution","q_journey","q_scope_guards","q_travel_gaps","q_decision_lines","q_anticipation","q_message_policy","q_plus_one","q_flight_follow","q_access","q_coach","q_handoff","q_x_access","q_reporting","q_reviewer_evidence","q_watch_health","q_random_workflows","q_authoring","q_watch_events","q_verified_outcomes","q_space_intent","q_upcoming","q_phone","q_follow_through","q_project_memory","q_next_step","q_space_design","q_spaces","q_widgets","q_computer","q_scenarios","q_dispatch","q_screening_reads","q_activity","q_tool_selection","q_app_connections","q_discovery","q_audit_edges","q_recall","q_storage","q_threads","q_continuity","q_mail_retries","q_recovery","q_voice","q_cron_guard","q_careers","q_parallel","q_batches","q_campaign","q_adaptive","q_initiative")


def exercise(installed):
    package=base/"hermes/plugins/jarvis-work"
    deployed=Path.home()/".hermes"
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        staging=root/"hermes/plugins/jarvis-work"
        staging.mkdir(parents=True)
        for name in (*runtime,"__init__"):
            rel=name+".py"
            source=package/rel
            if installed:
                actual=(deployed/("profiles/q/plugins/jarvis-work" if name=="__init__" else "jarvis-work"))/rel
                if actual.is_symlink() or actual.read_bytes()!=source.read_bytes():
                    raise ValueError("Deployment mismatch in "+rel)
                if name=="opportunities" and not (deployed/"jarvis-work/portable").exists():
                    reader=deployed/"profiles/q/scripts/q-opportunities.py"
                    if reader.is_symlink() or not reader.is_file() or reader.read_bytes()!=source.read_bytes():
                        raise ValueError("Scheduled inbox reader does not match the release")
                source=actual
            shutil.copyfile(source,staging/rel)
        catalog=package/"composio-actions.json.gz"
        if installed and (deployed/"jarvis-work"/catalog.name).read_bytes()!=catalog.read_bytes():
            raise ValueError("Deployment mismatch in action catalog")
        shutil.copyfile(catalog,staging/catalog.name)
        (root/"deploy").mkdir()
        shutil.copyfile(base/"deploy/q_brain_project.py",root/"deploy/q_brain_project.py")
        tests=root/"test"
        tests.mkdir()
        for name in (*fixtures,"jarvis_work_audit"):
            shutil.copyfile(base/"test"/(name+".py"),tests/(name+".py"))
        # Compile the verified staging copy once. Checked hashes invalidate
        # bytecode even if a fixture replaces a source with a same-size file.
        for source in staging.glob("*.py"):
            py_compile.compile(str(source),doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
        def run_fixture(name):
            subprocess.run([sys.executable,"-B",str(tests/(name+".py"))],cwd=tmp,check=True,timeout=120)
        # Each suite still gets its own Python process and temporary owner.
        workers=min(2,os.cpu_count() or 1)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for _ in pool.map(run_fixture,fixtures):
                pass


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--installed",action="store_true")
    exercise(parser.parse_args().installed)
