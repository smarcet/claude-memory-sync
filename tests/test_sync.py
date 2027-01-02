import importlib.util
import sys
import json
import io
import shutil
import base64
from types import SimpleNamespace
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPT=Path(__file__).resolve().parents[1]/"plugins/memory-sync/scripts/memory_sync.py"
sys.path.insert(0,str(SCRIPT.parent))
spec=importlib.util.spec_from_file_location("memory_sync",SCRIPT)
m=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=m
spec.loader.exec_module(m)

class MergeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name).resolve()
        self.a,self.b,self.state,self.conf=self.p/"a",self.p/"b",self.p/"state.json",self.p/"conflicts"
        self.a.mkdir(); self.b.mkdir()
    def set(self,root,name,data):
        m.atomic(root/name,data.encode())
    def reconcile(self,prefer=None,selected=None):
        state,n,c,imp=m.reconcile(self.a,self.b,self.state,self.conf,prefer,selected)
        m.save_json(self.state,state)
        return n,c,imp
    def test_import_and_export(self):
        self.set(self.a,"MEMORY.md","local")
        self.set(self.b,"other.md","remote")
        self.assertEqual(self.reconcile(),(2,[],True))
        self.assertEqual((self.a/"other.md").read_text(),"remote")
        self.assertEqual((self.b/"MEMORY.md").read_text(),"local")
    def test_sequential_updates_and_deletion(self):
        self.set(self.a,"MEMORY.md","one"); self.reconcile()
        self.set(self.b,"MEMORY.md","two"); self.reconcile()
        self.assertEqual((self.a/"MEMORY.md").read_text(),"two")
        (self.a/"MEMORY.md").unlink(); self.reconcile()
        self.assertFalse((self.b/"MEMORY.md").exists())
    def test_both_changed_conflict_and_resolution(self):
        self.set(self.a,"MEMORY.md","base"); self.reconcile()
        self.set(self.a,"MEMORY.md","local"); self.set(self.b,"MEMORY.md","remote")
        self.assertEqual(self.reconcile()[1],["MEMORY.md"])
        self.assertEqual((self.a/"MEMORY.md").read_text(),"local")
        self.assertEqual((self.b/"MEMORY.md").read_text(),"remote")
        self.assertTrue(list(self.conf.rglob("local.md")))
        self.assertFalse(self.reconcile("remote","MEMORY.md")[1])
        self.assertEqual((self.a/"MEMORY.md").read_text(),"remote")
    def test_first_import_conflict(self):
        self.set(self.a,"MEMORY.md","a"); self.set(self.b,"MEMORY.md","b")
        self.assertEqual(self.reconcile()[1],["MEMORY.md"])
    def test_deletion_conflict(self):
        self.set(self.a,"MEMORY.md","base"); self.reconcile()
        (self.a/"MEMORY.md").unlink(); self.set(self.b,"MEMORY.md","remote changed")
        self.assertEqual(self.reconcile()[1],["MEMORY.md"])
        self.assertFalse((self.a/"MEMORY.md").exists())
    def test_jsonl_is_ignored(self):
        self.set(self.a,"log.jsonl","private transcript")
        self.set(self.a,"nested/notes.md","note")
        self.reconcile()
        self.assertFalse((self.b/"log.jsonl").exists())
        self.assertTrue((self.b/"nested/notes.md").exists())
    def test_secret_refused(self):
        self.set(self.a,"MEMORY.md","token: ghp_abcdef0123456789abcdef0123")
        with self.assertRaises(m.SyncError): self.reconcile()
        self.assertFalse((self.b/"MEMORY.md").exists())
    def test_symlink_refused(self):
        (self.a/"evil.md").symlink_to("/etc/passwd")
        with self.assertRaises(m.SyncError): self.reconcile()

class IdentityTests(unittest.TestCase):
    def test_ssh_https_same(self):
        self.assertEqual(m.remote_id("git@github.com:OpenStackweb/Summit-API.git"),m.remote_id("https://github.com/openstackweb/summit-api"))
    def test_different_owners(self):
        self.assertNotEqual(m.remote_id("git@github.com:one/api.git"),m.remote_id("git@github.com:two/api.git"))
    def test_credentials_and_local_rejected(self):
        for value in ("https://user:password@github.com/a/b","/tmp/a","https://github.com/a/../b"):
            with self.assertRaises(m.SyncError): m.remote_id(value)

class GitWrapperTests(unittest.TestCase):
    def test_error_names_the_command_and_not_its_configuration(self):
        with tempfile.TemporaryDirectory() as tmp,self.assertRaises(m.SyncError) as failure:
            m.git(tmp,"-c","user.name=Someone","-c","commit.gpgsign=false","rev-parse","--verify","HEAD")
        self.assertEqual(str(failure.exception),"Git failed: rev-parse (exit 128)")

    def test_timed_out_command_leaves_nothing_running(self):
        # Git starts helpers of its own. This one would report that it outlived the timeout.
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(m.SyncError) as failure:
                m.git(tmp,"-c","alias.linger=!sleep 1 && touch survived","linger",timeout=.3)
            self.assertEqual(str(failure.exception),"Git timed out: linger")
            time.sleep(1.5)
            self.assertFalse((Path(tmp)/"survived").exists())

class GitIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name).resolve()
        self.remote=self.p/"remote.git"
        self.run_git(self.p,"init","--bare","--initial-branch=main",str(self.remote))
        seed=self.p/"seed"
        self.run_git(self.p,"clone",str(self.remote),str(seed))
        (seed/"README.md").write_text("test private memory repo")
        self.run_git(seed,"add","README.md")
        self.run_git(seed,"-c","user.name=Test","-c","user.email=test@example.com","commit","-m","init")
        self.run_git(seed,"push","origin","main")
        self.clients=[]
        for name in ("ubuntu","mac"):
            home=self.p/name; home.mkdir()
            root=home/"git"; root.mkdir()
            source=root/"api"; source.mkdir()
            self.run_git(source,"init")
            self.run_git(source,"remote","add","origin","git@github.com:org/API.git")
            cfgdir=home/".claude"; cfgdir.mkdir()
            mem=cfgdir/"projects"/m.slug(source)/"memory"; mem.mkdir(parents=True)
            data=home/"data"; data.mkdir()
            clone=data/"repo"
            self.run_git(data,"clone",str(self.remote),str(clone))
            cfg={"roots":[str(root)],"all_under_roots":True,"allowed":[],"excluded":[],"destination_id":"github.com/me/private","clone":str(clone),"branch":"main"}
            m.save_json(data/"config.json",cfg)
            self.clients.append((source,cfgdir,mem,data))
    def run_git(self,where,*args):
        subprocess.run(["git","-C",str(where),*args],check=True,capture_output=True)
    def sync(self,k,prefer=None,selected=None):
        source,cfgdir,mem,data=self.clients[k]
        # Local bare remote substitutes for GitHub. Identity verification itself
        # is covered separately; this bypass is ONLY in the test.
        with patch.object(m,"DATA",data),patch.object(m,"CONFIG",data/"config.json"),patch.object(m,"verify_destination"),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}):
            return m.sync(source,prefer=prefer,selected=selected)
    def test_two_clones_roundtrip_and_conflict(self):
        a,b=self.clients[0][2],self.clients[1][2]
        (a/"MEMORY.md").write_text("first")
        self.sync(0); self.sync(1)
        self.assertEqual((b/"MEMORY.md").read_text(),"first")
        (b/"MEMORY.md").write_text("second")
        self.sync(1); self.sync(0)
        self.assertEqual((a/"MEMORY.md").read_text(),"second")
        (a/"MEMORY.md").write_text("one machine")
        (b/"MEMORY.md").write_text("other machine")
        self.sync(0); result=self.sync(1)
        self.assertEqual(result["conflicts"],["MEMORY.md"])
        self.assertEqual((b/"MEMORY.md").read_text(),"other machine")
        self.sync(1,"remote","MEMORY.md")
        self.assertEqual((b/"MEMORY.md").read_text(),"one machine")
        self.assertFalse((self.clients[0][0]/"MEMORY.md").exists())
    def test_project_deny_and_scope(self):
        source,cfgdir,mem,data=self.clients[0]
        cfg=m.read_json(data/"config.json")
        cfg["excluded"]=["github.com/org/api"]
        with self.assertRaises(m.SyncError): m.project(source,cfg)

    def strand_a_commit(self,mine="mac.md",theirs="ubuntu.md"):
        # The second client commits a note while its push fails, then the first one publishes another.
        a,b=self.clients[0][2],self.clients[1][2]
        (b/mine).write_text("written on the mac")
        with patch.object(m,"push",side_effect=m.SyncError("offline")),self.assertRaises(m.SyncError):
            self.sync(1)
        (a/theirs).write_text("written on ubuntu")
        self.sync(0)

    def clone_state(self,k):
        clone=self.clients[k][3]/"repo"
        read=lambda *args: subprocess.run(["git","-C",str(clone),*args],capture_output=True,text=True).stdout.strip()
        return dict(branch=read("symbolic-ref","--short","HEAD"),dirty=read("status","--porcelain"),
                    rebasing=(clone/".git/rebase-merge").exists() or (clone/".git/rebase-apply").exists(),
                    pull_started=(self.clients[k][3]/"pull.started").exists())

    def leave_a_rebase(self,k):
        # A real rebase that stopped after replaying the stranded commit, as a killed pull leaves it.
        clone=self.clients[k][3]/"repo"
        env={**os.environ,"GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1"}
        subprocess.run(["git","-C",str(clone),"fetch","-q","origin"],check=True,env=env,capture_output=True)
        subprocess.run(["git","-C",str(clone),"-c","user.name=Test","-c","user.email=test@example.com",
                        "rebase","--exec","false","origin/main"],env=env,capture_output=True)
        self.assertTrue(self.clone_state(k)["rebasing"])

    def signing_program(self,then):
        program=self.p/"sign"
        program.write_text('#!/bin/sh\ntouch "$0.called"\n'+then+"\n")
        program.chmod(0o700)
        return str(program)

    def replay_stranded_commit_with(self,user_git_config):
        # Pulling has to replay the stranded commit on top of what the first client published.
        self.strand_a_commit()
        config=self.p/"gitconfig"
        config.write_text(user_git_config)
        with patch.dict(os.environ,{"GIT_CONFIG_GLOBAL":str(config),"GIT_CONFIG_NOSYSTEM":"1"}):
            self.sync(1)
        clone=self.clients[1][3]/"repo"
        read=lambda where,*args: subprocess.check_output(["git","-C",str(where),*args],text=True)
        notes="projects/github.com/org/api/memory/"
        self.assertLessEqual({notes+"mac.md",notes+"ubuntu.md"},set(read(self.remote,"ls-tree","-r","--name-only","main").split()))
        self.assertEqual((self.clients[1][2]/"ubuntu.md").read_text(),"written on ubuntu")
        self.assertEqual(read(clone,"symbolic-ref","--short","HEAD").strip(),"main")
        self.assertEqual(read(clone,"status","--porcelain"),"")
        self.assertEqual(read(clone,"rev-parse","HEAD"),read(self.remote,"rev-parse","main"))
        self.assertEqual(set(read(clone,"log","--format=%cn <%ce> %G?","origin/main~1..HEAD").splitlines()),
                         {"Claude Memory Sync <memory-sync@localhost> N"})
        self.assertFalse((self.p/"sign.called").exists())
        self.assertFalse(self.clone_state(1)["pull_started"])

    def test_stranded_commit_is_replayed_without_a_git_identity(self):
        self.replay_stranded_commit_with("[user]\n\tuseConfigOnly = true\n")

    def test_stranded_commit_is_replayed_when_commit_signing_fails(self):
        self.replay_stranded_commit_with("[user]\n\tname = Someone\n\temail = someone@example.invalid\n"
                                         "[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = "+self.signing_program("exit 1")+"\n")

    def test_stranded_commit_is_replayed_when_commit_signing_never_answers(self):
        self.replay_stranded_commit_with("[user]\n\tname = Someone\n\temail = someone@example.invalid\n"
                                         "[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = "+self.signing_program("sleep 20")+"\n")

    def sync_checking_the_branch(self,k):
        # Like sync(), but the clone's branch is verified for real, as an installed plugin does.
        source,cfgdir,mem,data=self.clients[k]
        identify=m.remote_id
        def local_remote_is_the_destination(url):
            return "github.com/me/private" if url.strip()==str(self.remote) else identify(url)
        with patch.object(m,"DATA",data),patch.object(m,"CONFIG",data/"config.json"),\
                patch.object(m,"remote_id",side_effect=local_remote_is_the_destination),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}):
            return m.sync(source)

    def test_timed_out_pull_does_not_leave_the_clone_in_a_rebase(self):
        self.strand_a_commit()
        stranded=self.git_head(self.clients[1][3]/"repo")
        run=m.git
        def cut_off_while_replaying(where,*args,**options):
            if "pull" in args:
                self.leave_a_rebase(1)
                raise m.SyncError("Git timed out: pull")
            return run(where,*args,**options)
        with patch.object(m,"git",side_effect=cut_off_while_replaying),self.assertRaises(m.SyncError) as failure:
            self.sync_checking_the_branch(1)
        self.assertEqual(str(failure.exception),"Git timed out: pull")
        self.assertEqual(self.clone_state(1),dict(branch="main",dirty="",rebasing=False,pull_started=False))
        self.assertEqual(self.git_head(self.clients[1][3]/"repo"),stranded)
        self.sync_checking_the_branch(1)
        self.assertEqual(self.git_head(self.clients[1][3]/"repo"),self.git_head(self.remote))

    def test_rebase_left_by_an_interrupted_pull_is_undone(self):
        self.strand_a_commit()
        self.leave_a_rebase(1)
        # The pull that started it never came back to clear its mark: the process was killed.
        (self.clients[1][3]/"pull.started").touch()
        self.sync_checking_the_branch(1)
        self.assertEqual(self.clone_state(1),dict(branch="main",dirty="",rebasing=False,pull_started=False))
        self.assertEqual(self.git_head(self.clients[1][3]/"repo"),self.git_head(self.remote))
        self.assertEqual((self.clients[1][2]/"ubuntu.md").read_text(),"written on ubuntu")

    def test_rebase_someone_is_resolving_by_hand_is_left_alone(self):
        self.strand_a_commit()
        self.leave_a_rebase(1)
        with self.assertRaises(m.SyncError) as failure:
            self.sync_checking_the_branch(1)
        self.assertEqual(str(failure.exception),"Memory clone has a rebase in progress; finish or abort it there")
        self.assertTrue(self.clone_state(1)["rebasing"])

    def test_mark_of_an_old_pull_does_not_claim_a_later_rebase_by_hand(self):
        self.strand_a_commit()
        data=self.clients[1][3]
        # A pull was killed before it replayed anything, and the next sync stops before pulling.
        (data/"pull.started").touch()
        (data/"repo/leftover.txt").write_text("not committed")
        with self.assertRaises(m.SyncError):
            self.sync_checking_the_branch(1)
        (data/"repo/leftover.txt").unlink()
        self.leave_a_rebase(1)
        with self.assertRaises(m.SyncError) as failure:
            self.sync_checking_the_branch(1)
        self.assertEqual(str(failure.exception),"Memory clone has a rebase in progress; finish or abort it there")
        self.assertTrue(self.clone_state(1)["rebasing"])

    def rules(self,k,*names,action="allow"):
        source,cfgdir,mem,data=self.clients[k]
        with patch.object(m,"DATA",data),patch.object(m,"CONFIG",data/"config.json"),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}),patch("sys.stdout",new=io.StringIO()):
            m.edit_rules(SimpleNamespace(action=action,names=names))

    def sync_rules(self,k,prefer=None,selected=None,hook=False):
        source,cfgdir,mem,data=self.clients[k]
        with patch.object(m,"DATA",data),patch.object(m,"CONFIG",data/"config.json"),patch.object(m,"verify_destination"),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}):
            if hook:
                # Real hook outside Git, including SessionStart stdout contract.
                with patch("sys.stdin",io.StringIO(json.dumps({"hook_event_name":"SessionStart","cwd":str(cfgdir)}))),patch("sys.stdout",new=io.StringIO()) as out:
                    m.hook()
                    self.assertEqual(out.getvalue(),"")
                return
            return m.sync(None,global_only=True,prefer=prefer,selected=selected)["global"]

    def test_rules_opt_in_roundtrip_and_protected_files(self):
        a,b=[c[1]/"rules" for c in self.clients]
        for path in (a,b):
            path.mkdir()
            (path/"standards-python.md").write_text("QL "+str(path))
            (path.parent/"CLAUDE.md").write_text("@AGENTS.md")
            (path.parent/"AGENTS.md").write_text("machine-specific")
        (a/"fn-custom.md").write_text("first")
        self.assertEqual(self.sync_rules(0)["changes"],0)
        self.rules(0,"fn-custom.md")
        self.sync_rules(0,hook=True)
        self.sync_rules(1,hook=True)
        self.assertFalse((b/"fn-custom.md").exists())
        # Even an unrelated rule placed in the remote is not imported.
        clone=self.clients[0][3]/"repo"
        (clone/"global/rules/standards-python.md").write_text("remote unrelated")
        self.run_git(clone,"add","global/rules/standards-python.md")
        self.run_git(clone,"-c","user.name=Test","-c","user.email=test@example.com","commit","-m","unrelated")
        self.run_git(clone,"push","origin","main")
        self.rules(1,"fn-custom.md")
        self.sync_rules(1,hook=True)
        self.assertEqual((b/"fn-custom.md").read_text(),"first")
        (b/"fn-custom.md").write_text("second")
        self.sync_rules(1); self.sync_rules(0)
        self.assertEqual((a/"fn-custom.md").read_text(),"second")
        for path in (a,b):
            self.assertEqual((path/"standards-python.md").read_text(),"QL "+str(path))
            self.assertEqual((path.parent/"CLAUDE.md").read_text(),"@AGENTS.md")
            self.assertEqual((path.parent/"AGENTS.md").read_text(),"machine-specific")
        self.assertFalse((clone/"global/CLAUDE.md").exists())

    def test_rules_conflict_delete_and_reenroll(self):
        a,b=[c[1]/"rules" for c in self.clients]
        a.mkdir(); b.mkdir()
        (a/"fn-custom.md").write_text("one")
        (b/"fn-custom.md").write_text("existing")
        self.rules(0,"fn-custom.md"); self.rules(1,"fn-custom.md")
        self.sync_rules(0)
        self.assertEqual(self.sync_rules(1)["conflicts"],["fn-custom.md"])
        self.assertEqual((b/"fn-custom.md").read_text(),"existing")
        self.sync_rules(1,"remote","fn-custom.md")
        (b/"fn-custom.md").unlink()
        self.assertEqual(self.sync_rules(1)["conflicts"],["fn-custom.md"])
        self.assertFalse((b/"fn-custom.md").exists())
        self.sync_rules(0)
        self.assertEqual((a/"fn-custom.md").read_text(),"one")
        self.sync_rules(1,"remote","fn-custom.md")
        self.rules(1,"fn-custom.md",action="exclude")
        (a/"fn-custom.md").write_text("new")
        self.sync_rules(0); self.sync_rules(1)
        self.assertEqual((b/"fn-custom.md").read_text(),"one")
        self.rules(1,"fn-custom.md")
        self.assertEqual(self.sync_rules(1)["conflicts"],["fn-custom.md"])

    def test_global_guardrails(self):
        a=self.clients[0][1]/"rules"; a.mkdir()
        for name in ("../CLAUDE.md","*.md","AGENTS.md","foo/bar.md","x.json"):
            with self.assertRaises(m.SyncError): self.rules(0,name)
        (a/"sensitive.md").write_text("ghp_abcdefghijklmnopqrstuvwxyz012345")
        with self.assertRaises(m.SyncError): self.rules(0,"sensitive.md")
        (a/"link.md").symlink_to("/etc/passwd")
        with self.assertRaises(m.SyncError): self.rules(0,"link.md")
        (a/"Case.md").write_text("other")
        with self.assertRaises(m.SyncError): self.rules(0,"case.md")

    def test_mixed_hook_project_and_rules(self):
        source,cfgdir,mem,data=self.clients[0]
        (cfgdir/"rules").mkdir()
        (cfgdir/"rules"/"fn-custom.md").write_text("global")
        (mem/"MEMORY.md").write_text("project")
        self.rules(0,"fn-custom.md")
        with patch.object(m,"DATA",data),patch.object(m,"CONFIG",data/"config.json"),patch.object(m,"verify_destination"),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}):
            result=m.sync(source,include_global=True)
        self.assertEqual(result["changes"],1)
        self.assertEqual(result["global"]["changes"],1)
        self.assertTrue((data/"repo/global/rules/fn-custom.md").exists())
        self.assertTrue((data/"repo/projects/github.com/org/api/memory/MEMORY.md").exists())

    # Test double for age CLI: this is NOT encryption. Only used under mock.
    def fake_age(self,args,data=b""):
        if args[0]=="age-keygen":
            return ("age1"+"q"*58+"\n").encode()
        if "-r" in args:
            return m.session_sync.HEADER+base64.b64encode(data)
        if "-d" in args:
            return base64.b64decode(data[len(m.session_sync.HEADER):])
        raise AssertionError(args)

    def session_env(self,k):
        source,cfgdir,mem,data=self.clients[k]
        return patch.multiple(m,DATA=data,CONFIG=data/"config.json"),patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)})

    def setup_sessions(self,k,device=None,enabled=True):
        source,cfgdir,mem,data=self.clients[k]
        identity=data/"age.key"
        identity.write_text("synthetic test key")
        identity.chmod(0o600)
        cfg=m.read_json(data/"config.json")
        cfg["sessions"]={"enabled":enabled,"all_authorized_projects":True,"allowed":[],
                         "device":device or ("%032x"%(k+1)),"identity":str(identity),
                         "recipient":"age1"+"q"*58}
        m.save_json(data/"config.json",cfg)
        return cfg

    def transcript(self,k,value,session="12345678-1234-1234-1234-123456789abc"):
        source,cfgdir,mem,data=self.clients[k]
        p=mem.parent/(session+".jsonl")
        p.write_text(json.dumps({"type":"user","message":{"content":value}})+"\n")
        return p,session

    def session_hook(self,k,p,session,event="SessionEnd"):
        env1,env2=self.session_env(k)
        with env1,env2,patch.object(m.session_queue,"start"),patch.object(m,"verify_destination"),patch.object(m.session_sync,"age_run",side_effect=self.fake_age),patch("sys.stdin",io.StringIO(json.dumps({"hook_event_name":event,"cwd":str(self.clients[k][0]),"session_id":session,"transcript_path":str(p)}))),patch("sys.stdout",new=io.StringIO()) as out:
            m.hook()
            self.assertEqual(out.getvalue(),"")

    def session_cmd(self,k,action,**kwargs):
        env1,env2=self.session_env(k)
        args=SimpleNamespace(action=action,cwd=str(self.clients[k][0]),**kwargs)
        with env1,env2,patch.object(m,"verify_destination"),patch.object(m.session_sync,"age_run",side_effect=self.fake_age),patch("sys.stdout",new=io.StringIO()) as out:
            result=m.session_sync.command(m,args)
            return out.getvalue(),result

    def test_session_auto_disabled_then_roundtrip(self):
        a,b=self.clients
        p,session=self.transcript(0,"PRIVATE_TRANSCRIPT_MARKER")
        self.session_hook(0,p,session)
        self.assertFalse((a[3]/"repo/sessions").exists())
        cfg=self.setup_sessions(0)
        self.setup_sessions(1)
        self.session_hook(0,p,session)
        cipher=a[3]/"repo/sessions/github.com/org/api"/session/(cfg["sessions"]["device"]+".jsonl.age")
        self.assertTrue(cipher.is_file())
        self.assertTrue(cipher.read_bytes().startswith(m.session_sync.HEADER))
        self.assertNotIn(b"PRIVATE_TRANSCRIPT_MARKER",cipher.read_bytes())
        before=self.git_head(a[3]/"repo")
        self.session_hook(0,p,session)
        self.assertEqual(before,self.git_head(a[3]/"repo"))
        # Fetch automatically at SessionStart without importing into native paths.
        self.session_hook(1,b[2].parent/(session+".jsonl"),session,"SessionStart")
        self.assertTrue((b[3]/"repo/sessions/github.com/org/api"/session/cipher.name).is_file())
        self.assertFalse((b[2].parent/(session+".jsonl")).exists())
        text,_=self.session_cmd(1,"list")
        self.assertEqual(json.loads(text)[0]["session"],session)
        text,_=self.session_cmd(1,"restore",session=session,device=None,allow_revision_mismatch=False)
        restored=Path(text.strip())
        self.assertEqual(restored.read_bytes(),p.read_bytes())
        self.assertEqual(restored.stat().st_mode&0o777,0o600)
        self.assertFalse((b[2].parent/(session+".jsonl")).exists())

    def git_head(self,where):
        return subprocess.check_output(["git","-C",str(where),"rev-parse","HEAD"],text=True).strip()

    def test_session_append_and_divergence_device_isolation(self):
        a,b=self.clients
        ca=self.setup_sessions(0); cb=self.setup_sessions(1)
        p,session=self.transcript(0,"first")
        self.session_hook(0,p,session)
        with p.open("a") as f: f.write('{"type":"assistant","message":"second"}\n')
        self.session_hook(0,p,session)
        dest=a[3]/"repo/sessions/github.com/org/api"/session/(ca["sessions"]["device"]+".jsonl.age")
        first=dest.read_bytes()
        p.write_text('{"type":"user","message":"diverged"}\n')
        self.session_hook(0,p,session)
        self.assertEqual(dest.read_bytes(),first)
        q,_=self.transcript(1,"separate device",session)
        self.session_hook(1,q,session)
        text,_=self.session_cmd(0,"list")
        self.assertEqual(len(json.loads(text)),2)
        with self.assertRaises(m.session_sync.SessionError):
            self.session_cmd(0,"restore",session=session,device=None,allow_revision_mismatch=False)
        text,_=self.session_cmd(0,"restore",session=session,device=cb["sessions"]["device"],allow_revision_mismatch=False)
        self.assertEqual(Path(text.strip()).read_bytes(),q.read_bytes())

    def test_session_scope_and_malformed_transcript(self):
        a=self.clients[0]
        cfg=self.setup_sessions(0)
        p,session=self.transcript(0,"marker")
        cfg["sessions"]["all_authorized_projects"]=False
        m.save_json(a[3]/"config.json",cfg)
        self.session_hook(0,p,session)
        self.assertFalse((a[3]/"repo/sessions").exists())
        cfg["sessions"]["all_authorized_projects"]=True
        m.save_json(a[3]/"config.json",cfg)
        wrong=a[1]/p.name
        wrong.write_bytes(p.read_bytes())
        self.session_hook(0,wrong,session)
        self.assertFalse((a[3]/"repo/sessions").exists())
        p.write_bytes(b'{"incomplete":')
        self.session_hook(0,p,session)
        self.assertFalse((a[3]/"repo/sessions").exists())

    def test_session_resume_forks_and_preserves_native(self):
        a,b=self.clients
        self.setup_sessions(0); self.setup_sessions(1)
        p,session=self.transcript(0,"first")
        self.session_hook(0,p,session)
        # No Claude execution in tests; only inspect the intended invocation.
        def launcher(args,cwd):
            self.assertEqual(args[0:2],["claude","--resume"])
            self.assertEqual(args[-1],"--fork-session")
            self.assertEqual(Path(args[2]).read_bytes(),p.read_bytes())
            self.assertEqual(cwd,b[0])
            return 0
        with patch.object(m.session_sync.subprocess,"call",side_effect=launcher):
            _,code=self.session_cmd(1,"resume",session=session,device=None,allow_revision_mismatch=False)
        self.assertEqual(code,0)
        self.assertEqual(list((b[3]/"session-imports").iterdir()),[])
        self.assertFalse((b[2].parent/(session+".jsonl")).exists())

    def test_session_revision_warning_and_opt_in_guard(self):
        a,b=self.clients
        self.setup_sessions(0); self.setup_sessions(1)
        self.run_git(a[0],"-c","user.name=Test","-c","user.email=test@example.com","commit","--allow-empty","-m","original")
        p,session=self.transcript(0,"first")
        self.session_hook(0,p,session)
        self.run_git(b[0],"-c","user.name=Test","-c","user.email=test@example.com","commit","--allow-empty","-m","different revision")
        original,local=self.git_head(a[0]),self.git_head(b[0])
        (b[0]/"unsaved.md").write_text("work in progress")
        with patch("sys.stderr",new=io.StringIO()) as err:
            text,_=self.session_cmd(1,"restore",session=session,device=None)
        self.assertEqual(Path(text.strip()).read_bytes(),p.read_bytes())
        self.assertIn("warning",err.getvalue())
        self.assertIn(original[:12],err.getvalue())
        self.assertIn(local[:12],err.getvalue())
        with self.assertRaisesRegex(m.session_sync.SessionError,"--strict-revision"):
            self.session_cmd(1,"restore",session=session,device=None,strict_revision=True)
        with patch("sys.stderr",new=io.StringIO()) as err:
            text,_=self.session_cmd(1,"restore",session=session,device=None,allow_revision_mismatch=True)
        self.assertEqual(err.getvalue(),"")
        self.assertEqual(Path(text.strip()).read_bytes(),p.read_bytes())
        self.assertEqual(self.git_head(b[0]),local)
        self.assertEqual((b[0]/"unsaved.md").read_text(),"work in progress")

    def test_session_enable_disable_key_permissions(self):
        a=self.clients[0]
        key=a[3]/"session.key"
        key.write_text("synthetic key")
        key.chmod(0o644)
        kwargs={"identity":str(key),"authorize_all":True,"allow":[]}
        with patch.object(m.session_sync.shutil,"which",return_value="/mock/age"):
            with self.assertRaises(m.session_sync.SessionError):
                self.session_cmd(0,"enable",**kwargs)
            key.chmod(0o600)
            text,_=self.session_cmd(0,"enable",**kwargs)
            config=json.loads(text)
            self.assertTrue(config["enabled"])
            self.assertNotIn("synthetic key",text)
            device=config["device"]
            self.session_cmd(0,"disable")
            text,_=self.session_cmd(0,"enable",**kwargs)
            self.assertEqual(json.loads(text)["device"],device)

    def test_session_crypto_failure_does_not_publish_plaintext(self):
        a=self.clients[0]
        cfg=self.setup_sessions(0)
        p,session=self.transcript(0,"PRIVATE")
        env1,env2=self.session_env(0)
        with env1,env2,patch.object(m.session_sync,"age_run",return_value=b"not encrypted"):
            with self.assertRaises(m.session_sync.SessionError):
                m.session_sync.snapshot(m,a[3]/"repo",cfg,a[0],"github.com/org/api",session)
        self.assertFalse((a[3]/"repo/sessions").exists())

    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"),"age binaries not installed; real crypto integration test")
    def test_real_age_roundtrip(self):
        a=self.clients[0]
        key=a[3]/"real.key"
        subprocess.run(["age-keygen","-o",str(key)],check=True,capture_output=True)
        key.chmod(0o600)
        recipient=subprocess.check_output(["age-keygen","-y",str(key)],text=True).strip()
        cfg=self.setup_sessions(0)
        cfg["sessions"].update(identity=str(key),recipient=recipient)
        m.save_json(a[3]/"config.json",cfg)
        p,session=self.transcript(0,"REAL_AGE_MARKER")
        env1,env2=self.session_env(0)
        with env1,env2,patch.object(m,"verify_destination"):
            repo=a[3]/"repo"
            m.session_sync.snapshot(m,repo,cfg,a[0],"github.com/org/api",session)
            device=cfg["sessions"]["device"]
            dest=repo/"sessions/github.com/org/api"/session/(device+".jsonl.age")
            self.assertNotIn(b"REAL_AGE_MARKER",dest.read_bytes())
            _,data=m.session_sync.decrypt(m,cfg,dest,"github.com/org/api",session,device)
            self.assertEqual(data,p.read_bytes())

    def test_custom_memory_skip(self):
        source,cfgdir,mem,data=self.clients[0]
        (cfgdir/"settings.json").write_text(json.dumps({"autoMemoryDirectory":"~/custom"}))
        with patch.dict(os.environ,{"CLAUDE_CONFIG_DIR":str(cfgdir)}):
            with self.assertRaises(m.SyncError): m.native_memory(source)

if __name__=="__main__":
    unittest.main(verbosity=2)
