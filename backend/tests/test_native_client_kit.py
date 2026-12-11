"""Native kit migration guards; no installed file writes or network."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('native_kit_renderer',ROOT/'tools/render_native_client_kit.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)

class RenderTests(unittest.TestCase):
 def test_code_numeric_only_and_audit_labels_are_retained(self):
  text="$x=$m.ResolveToken([uint32]0x06000001); $label='0x06000001 unchanged' # 0x06000001\n"
  rows=list(r.token_occurrences(text,'test.ps1'))
  self.assertEqual([x['kind'] for x in rows],['code','literal','comment'])
  self.assertEqual(sum(x['required'] for x in rows),1)
  got=r.translate_source(text,'test.ps1',{'0x06000001':'0x06000002'},r.PROOF_LITERALS)
  self.assertIn('[uint32]0x06000002',got)
  self.assertIn("'0x06000001 unchanged' # 0x06000001",got)
 def test_runtime_token_string_is_translated(self):
  text="if($entry.token -in @('0x04000001','0x04000002')){}\n$fullIL['0x06000003'].serialized=$actual\n"
  tokens={'0x04000001':'0x04000011','0x04000002':'0x04000012','0x06000003':'0x06000013'}
  got=r.translate_source(text,'test.ps1',tokens,r.PROOF_LITERALS)
  for v in tokens.values():self.assertIn(v,got)
 def test_external_unity_token_does_not_follow_game_token(self):
  text="$range=$unity.ResolveToken([uint32]0x060017C5);$other=$module.ResolveToken([uint32]0x060017C5)\n"
  rows=list(r.token_occurrences(text,'test.ps1'))
  self.assertEqual([x['kind'] for x in rows],['external','code'])
  got=r.translate_source(text,'test.ps1',{'0x060017C5':'0x06000001'},r.PROOF_LITERALS)
  self.assertIn('$unity.ResolveToken([uint32]0x060017C5)',got)
  self.assertIn('$module.ResolveToken([uint32]0x06000001)',got)
 def test_csharp_literals_and_comments_are_not_rewritten(self):
  text='var x=m.ResolveMethod(0x06000001); var label="0x06000001 unchanged"; // 0x06000001\n'
  got=r.translate_source(text,'test.cs',{'0x06000001':'0x06000002'},r.PROOF_LITERALS)
  self.assertIn('ResolveMethod(0x06000002)',got)
  self.assertIn('"0x06000001 unchanged"; // 0x06000001',got)
 def test_embedded_csharp_is_translated(self):
  text="Add-Type -TypeDefinition @'\nvar x=m.ResolveMethod(0x06000001);var label=\"0x06000001\";\n'@\n"
  got=r.translate_source(text,'test.ps1',{'0x06000001':'0x06000002'},r.PROOF_LITERALS)
  self.assertIn('ResolveMethod(0x06000002)',got)
  self.assertIn('label="0x06000001"',got)
 def test_unterminated_source_does_not_guess(self):
  for text in ["$a='unterminated",'<# comment','@\'\nvar x=1;']:
   with self.subTest(text=text),self.assertRaises(ValueError):list(r.source_spans(text,'ps1'))
 def test_invalid_token_kind_and_name_map_are_rejected(self):
  for mapping in [{'tokens':{'0x06000001':'0x04000002'}},{'tokens':{},'names':{'old':['new','ambiguous']}}]:
   with self.subTest(mapping=mapping),self.assertRaises(ValueError):r._normalized_map(mapping)
 def fixture(self,base):
  source=base/'source';(source/'tools').mkdir(parents=True)
  alias=source/r.ALIAS_PATH;alias.parent.mkdir(parents=True);alias.write_text(json.dumps({'s_12345678':'old-name','s_99999999':'unused-name'}),'utf-8')
  files=['native_pve_rounds.ps1','native_permanent_rounds.ps1','native_roguelike_rounds.ps1']
  for name in files:
   (source/'tools'/name).write_text("$x=$module.ResolveMethod(0x060005E4);$aliases=Get-Content '"+r.ALIAS_PATH+"'\n$alias='s_12345678'\nif($getter -cne '027B0E0500042A' -or $setter -cne '02037D0E0500042A'){throw 'changed'}\n",'utf-8')
  init={'schema':1,'source_client_sha256':'a'*64,'native_proof':{'contract':'same','is_battle_playing':True,**r.PROOF_LITERALS},'scripts':{name:'oldhash' for name in files}}
  (source/'tools/native_battle_initialization.json').write_text(json.dumps(init),'utf-8')
  mapping={'tokens':{'0x060005E4':'0x06000010','0x0400050E':'0x04000123'},'names':{'old-name':'new-name'}}
  return source,files,mapping
 def test_rendered_kit_is_unbuilt_with_new_field_il_and_hashes(self):
  with tempfile.TemporaryDirectory() as t:
   base=Path(t);source,files,mapping=self.fixture(base);out=base/'output'
   report=r.render_kit(mapping,out,assembly_sha='b'*64,source_root=source,files=files)
   self.assertFalse(report['ready']);self.assertEqual(report['status'],'rendered_unbuilt')
   self.assertEqual(report['initialization']['translated']['getter_il'],'027B230100042A')
   self.assertEqual(report['initialization']['translated']['setter_il'],'02037D230100042A')
   for filename,want in report['files'].items():self.assertEqual(r.sha256((out/filename).read_bytes()),want)
   text=(out/'tools'/files[0]).read_text('utf-8')
   self.assertIn("'027B230100042A'",text);self.assertIn('"$PSScriptRoot/../aliases.json"',text)
   self.assertEqual(json.loads((out/'aliases.json').read_text('utf-8')),{'s_12345678':'new-name'})
   init=json.loads((out/'tools/native_battle_initialization.json').read_text('utf-8'))
   for filename,want in init['scripts'].items():self.assertEqual(r.sha256((out/'tools'/filename).read_bytes()),want)
   self.assertEqual(report['game_requests_sent'],0)
 def test_missing_token_or_used_alias_writes_nothing(self):
  for mode in ['token','alias']:
   with self.subTest(mode=mode),tempfile.TemporaryDirectory() as t:
    base=Path(t);source,files,mapping=self.fixture(base);out=base/'output'
    if mode=='token':mapping['tokens'].pop('0x0400050E')
    else:mapping['names'].clear()
    with self.assertRaisesRegex(ValueError,'incomplete'):r.render_kit(mapping,out,assembly_sha='b'*64,source_root=source,files=files)
    self.assertFalse(out.exists())
 def test_existing_kit_is_never_overwritten(self):
  with tempfile.TemporaryDirectory() as t:
   base=Path(t);source,files,mapping=self.fixture(base);out=base/'output';out.mkdir();(out/'keep').write_text('keep')
   with self.assertRaisesRegex(ValueError,'already exists'):r.render_kit(mapping,out,assembly_sha='b'*64,source_root=source,files=files)
   self.assertEqual((out/'keep').read_text(),'keep')
 def test_crlf_source_fingerprint_uses_actual_file_bytes(self):
  with tempfile.TemporaryDirectory() as t:
   base=Path(t);source,files,mapping=self.fixture(base);out=base/'output'
   path=source/'tools'/files[0]
   path.write_bytes(path.read_bytes().replace(b'\n',b'\r\n'))
   report=r.render_kit(mapping,out,assembly_sha='b'*64,source_root=source,files=files)
   self.assertEqual(report['source_sha256'][files[0]],r.sha256(path.read_bytes()))

if __name__=='__main__':unittest.main(verbosity=2)
