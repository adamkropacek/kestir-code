"""Exercise the production scroll handlers with deterministic layout and event timing."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the scroll tests")
class MessageScroll(unittest.TestCase):
    def run_js(self, checks):
        page = (ROOT / "index.html").read_text()
        viewer = (ROOT / "viewer.js").read_text()
        code = [
            FIXTURE,
            next(line for line in page.splitlines() if line.startswith("const busy =")),
            page[page.index("function hasUnreadReply("):page.index("function renderList(")],
            page[page.index("function streamReply("):page.index("function runSummary(")],
            page[page.index("const messageScroll ="):page.index("function resizeInput(")],
            viewer[viewer.index("function keepPosition("):viewer.index("async function load(holder")],
            "messageScroll.toEnd();",
            checks,
        ]
        run = subprocess.run(["node", "-"], input="\n".join(code), capture_output=True,
                             text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_stream_and_scrolling_before_a_resize(self):
        self.run_js("""
        const live={dataset:{},isConnected:true,querySelector(){return null}};
        streamReply(live,{text:'first'}); resize(thread);
        assert.equal(feed.scrollTop,620);
        // Scrolling only one line, even before the scroll event, releases the end.
        feed.scrollTop-=20;
        streamReply(live,{append:true,text:' second'}); resize(thread); scroll();
        assert.equal(feed.scrollTop,600);
        assert.ok(jump.hidden);
        feed.clientHeight-=60; resize(feed);
        assert.equal(feed.scrollTop,600);
        feed.scrollTop=feed.scrollHeight; scroll();
        feed.clientHeight-=20; resize(feed);
        assert.equal(feed.scrollTop,720);
        streamReply(live,{append:true,text:' third'}); resize(thread);
        assert.equal(feed.scrollTop,740);
        """)

    def test_only_completed_states_offer_a_jump(self):
        self.run_js("""
        feed.scrollTop=580; scroll();
        for (const status of ['running','sending','queued','stopped','idle','steered']) {
          chat.status=status; messageScroll.refresh();
          assert.ok(jump.hidden,status);
        }
        for (const status of ['waiting','done','incomplete','error','interrupted']) {
          chat.status=status; messageScroll.refresh();
          assert.equal(feed.scrollTop,580);
          assert.equal(jump.hidden,false,status);
          jump.onclick();
          assert.equal(feed.scrollTop,600);
          assert.ok(jump.hidden && feed.focused);
          feed.scrollTop=580; scroll();
        }
        preview.hidden=false; resize(preview);
        assert.ok(jump.hidden);
        preview.hidden=true; chat=null; messageScroll.refresh();
        assert.ok(jump.hidden);
        """)

    def test_late_images_history_and_phone(self):
        self.run_js("""
        const image=bottom=>({closest:()=>feed,getBoundingClientRect:()=>({bottom})});
        const grow=()=>feed.scrollHeight+=200;
        keepPosition(image(380),grow); resize(thread);
        assert.equal(feed.scrollTop,800);
        feed.scrollTop=150; scroll();
        keepPosition(image(500),grow); resize(thread);
        assert.equal(feed.scrollTop,150);
        keepPosition(image(-12),grow); resize(thread);
        assert.equal(feed.scrollTop,350);
        loadingEarlier=true; grow(); resize(thread);
        feed.scrollTop+=200; loadingEarlier=false; messageScroll.record();
        assert.equal(feed.scrollTop,550);
        desktop=false; chat.status='done'; chat.ends_in_question=true;
        feed.clientHeight=240; resize(feed);
        assert.equal(jump.hidden,false);
        jump.onclick(); grow(); resize(thread);
        assert.equal(feed.scrollTop,1760);
        feed.scrollHeight=200; feed.scrollTop=0; resize(thread);
        assert.ok(jump.hidden);
        """)


FIXTURE = """
const assert=require('node:assert/strict');
let active='A', chat={id:active,status:'running',messages:[{}]}, desktop=true;
let loadingEarlier=false, scroll, top=0;
const feed={clientHeight:400,scrollHeight:1000,
  get scrollTop(){return top},
  set scrollTop(value){top=Math.max(0,Math.min(value,this.scrollHeight-this.clientHeight))},
  addEventListener(event,fn){assert.equal(event,'scroll');scroll=fn},
  focus(opts){this.focused=opts.preventScroll},
  getBoundingClientRect(){return {top:0}}
};
const thread={}, jump={hidden:true}, preview={hidden:true};
const $=id=>({messages:feed,thread,'jump-latest':jump,'sent-preview':preview})[id];
const observers=new Map(), resize=element=>observers.get(element)();
class ResizeObserver {
  constructor(fn){this.fn=fn}
  observe(el){observers.set(el,this.fn)}
}
const matchMedia=()=>({matches:true}), cancelAnimationFrame=()=>{};
const requestAnimationFrame=fn=>fn(performance.now());
function renderReply(){feed.scrollHeight+=20}
"""


if __name__ == "__main__":
    unittest.main()
