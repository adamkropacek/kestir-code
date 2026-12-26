"""Local analytics and agent reports. No network, external programs or real accounts."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import core
import events
import extensions
import live_run


class SavedReports(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('providers.codex_models', return_value=[]))
        self.enterContext(patch('providers.claude_models', return_value=[]))
        self.enterContext(patch('providers.WORKSPACE', self.base / 'workspace'))
        self.rid = uuid.uuid4().hex

    @staticmethod
    def provider(name, text, history, image, cancel, *, options):
        events.progress(options, {'type':'item.started','item':{
            'type':'sub_agent_activity','agent_thread_id':'worker','agent_path':'/root/review_changes','kind':'started'}})
        events.codex_child(options,'worker','turn/completed',{'turn':{'id':'result','status':'completed','items':[
            {'type':'reasoning','text':'hidden thoughts'},
            {'type':'agentMessage','phase':'commentary','text':'Reviewing the page.'},
            {'type':'commandExecution','id':'cmd','command':'cat /hidden/view.html',
             'status':'completed','aggregatedOutput':'hidden contents'},
            {'type':'agentMessage','phase':'final_answer','text':'Reviewed the changes.\nPassword: hidden secret'}]}})
        for size in (110,210,210):
            events.progress(options,{'type':'usage','model':'gpt-test',
                'usage':{'input_tokens':40},'total':{'inputTokens':size, 'cachedInputTokens':50,
                    'outputTokens':65,'reasoningOutputTokens':25}})
        events.progress(options,{'type':'turn.completed'})
        return 'Complete.'

    def test_tool_loop_total_does_not_replace_context(self):
        opts = dict(request_id=self.rid,chat_id='example')
        events.progress(opts, dict(type='usage', usage=dict(input_tokens=42)))
        events.progress(opts, {'type':'turn.completed','cumulative_only':True,
                               'usage':dict(input_tokens=900,output_tokens=11)})
        self.assertEqual(events.turn_usage('example',self.rid),('',900,11))
        self.assertEqual(events.context_tokens('example',self.rid),42)
        self.assertIsNone(events.context_tokens('different',self.rid))

    def test_context_survives_restart_without_using_cumulative_usage(self):
        chat = core.Chat(self.base, self.provider)
        try:
            cid = chat.submit(dict(request_id=self.rid,text='Review',provider='codex'))['chat_id']
            with chat.lock:
                self.assertTrue(chat.lock.wait_for(lambda: not chat.busy(),timeout=4))
        finally:
            chat.close()
        events.forget_chat(cid, [self.rid])
        chat = core.Chat(self.base, self.provider)
        self.addCleanup(chat.close)
        self.assertEqual(chat.saved_context(self.rid),40)
        self.assertIsNone(chat.saved_context('unknown'))
        with chat.lock, chat.db as db:
            self.assertEqual(db.execute("SELECT input_tokens FROM turn_usage WHERE request_id=?", (self.rid,)).fetchone()[0],210)
            db.execute("UPDATE turns SET context_tokens=NULL WHERE request_id=?", (self.rid,))
        self.assertIsNone(chat.saved_context(self.rid))

    def test_context_recovery_requires_matching_thread_turn_and_totals(self):
        from datetime import datetime
        import run_history
        thread='01988888-0000-7000-a000-000000000001'
        when=datetime.fromtimestamp(int('019888880000',16)/1000)
        folder=self.base/'.codex'/'sessions'/when.strftime('%Y/%m/%d')
        folder.mkdir(parents=True)
        path=folder/('rollout-test-'+thread+'.jsonl')
        meta=dict(type='session_meta',payload=dict(id=thread))
        data=[dict(type='event_msg',payload=p) for p in [
            dict(type='task_started', turn_id='a'),
            dict(type='token_count',info=dict(last_token_usage=dict(input_tokens=137),
                                               total_token_usage=dict(input_tokens=4100,output_tokens=42))),
            dict(type='task_complete',turn_id='a')]]
        with patch.object(Path,'home',return_value=self.base.resolve()):
            def load(turn='a',total=4100):
                return run_history.codex_context(thread,turn,total,42)
            def write(rows):
                path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
            write([meta,*data])
            self.assertEqual(load(),137)
            self.assertIsNone(load('b'))
            self.assertIsNone(load(total=4000))
            write([meta,*data[:-1]])
            self.assertIsNone(load())
            write([dict(type='session_meta',payload=dict(id='other')),*data])
            self.assertIsNone(load())
            path.write_text('broken')
            self.assertIsNone(load())

    def test_persist_clean_result_and_cumulative_usage_once(self):
        chat = core.Chat(self.base, self.provider)
        try:
            cid = chat.submit(dict(request_id=self.rid,text='Private prompt',provider='codex'))['chat_id']
            with chat.lock:
                self.assertTrue(chat.lock.wait_for(lambda: not chat.busy(),timeout=4))
            before = extensions.subagents(chat,cid)['agents']
            self.assertEqual(len(before),1)
            self.assertEqual(before[0]['summary'],'Reviewed the changes.')
            self.assertEqual(before[0]['summary_kind'],'answer')
            self.assertNotIn('hidden',json.dumps(before))
        finally:
            chat.close()
        events.forget_chat(cid, [self.rid])
        chat = core.Chat(self.base, self.provider)
        self.addCleanup(chat.close)
        self.assertEqual(extensions.subagents(chat,cid)['agents'],before)
        aid = before[0]['id']
        detail = extensions.subagents(chat, cid, aid)
        self.assertEqual(detail['parent_text'], 'Private prompt')
        self.assertEqual(detail['activity']['entries'][0], {'note':'Reviewing the page.'})
        self.assertEqual(detail['activity']['entries'][1]['fact']['target'], 'view.html')
        self.assertNotIn('hidden', json.dumps(detail))
        self.assertNotIn('activity', extensions.subagents(chat,cid))
        branch = chat.branch({'chat_id':cid})['id']
        self.assertEqual(extensions.subagents(chat, branch, aid), {'agents':[]})
        self.assertEqual(extensions.subagents(chat,branch)['agents'],[])
        report = extensions.analytics(chat)
        row, = report['days']
        self.assertEqual((row['total'],row['characters'],row['model'],row['measured']),(1,14,'gpt-test',1))
        self.assertEqual((row['input_tokens'],row['output_tokens']),(210,65))
        self.assertNotIn('Private prompt', json.dumps(report['days']))
        self.assertNotIn('Reviewed the changes.',json.dumps(chat.detail(cid)))
        chat._delete_chat(cid)
        for table in ('turn_usage','agent_results','agent_activity'):
            self.assertEqual(chat.db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_provider_totals_and_unknown_values(self):
        opts = dict(request_id=self.rid,chat_id='example')
        read = lambda: events.turn_usage('example',self.rid)
        events.progress(opts,{'type':'usage','usage':{'input_tokens':65}})
        self.assertIsNone(read())
        for value in (True, -3, 10**30, None, '12'):
            events.progress(opts,{'type':'turn.completed','usage':{'input_tokens':value,'output_tokens':7}})
            self.assertIsNone(read())
        events.progress(opts,{'type':'result','usage':dict(input_tokens=7,cache_read_input_tokens=20,
            cache_creation_input_tokens=10, output_tokens=8), 'modelUsage':{'claude-test':{'inputTokens':7,'outputTokens':8}}})
        self.assertEqual(read(),('claude-test',37,8))
        self.assertIsNone(events.turn_usage('different',self.rid))
        self.assertNotIn('_usage',events.read(self.rid))

    def test_codex_totals_are_separate_from_last_context(self):
        opts = dict(request_id=self.rid,chat_id='example',workspace=str(self.base),effort='high',live_input=None)
        client = live_run.Codex(lambda record:None,('hello',None),opts)
        for i,result in enumerate([{}, {'thread':{'id':'parent'},'model':'gpt-example'}, {'turn':{'id':'t'}}],1):
            client.event({'id':i,'result':result})
        client.event(dict(method='thread/tokenUsage/updated',params=dict(threadId='parent',turnId='t',
            tokenUsage=dict(last=dict(inputTokens=13),total=dict(inputTokens=245,outputTokens=12)))))
        self.assertEqual(events.turn_usage('example',self.rid),('gpt-example',245,12))
        self.assertEqual(events.read(self.rid)['tokens'],13)
