"""Optional real-browser regression for the generated bilingual documentation.

Run with PROGRAMGEN_DOCS_BROWSER=1 after installing the docs-test extra.
"""
import functools
import hashlib
import json
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
import os
from pathlib import Path
import threading
import pytest

pytestmark=pytest.mark.skipif(os.environ.get('PROGRAMGEN_DOCS_BROWSER')!='1',reason='Opt-in documentation browser checks')
ROOT=Path(__file__).parents[1]

@pytest.fixture(scope='module')
def documentation_site(tmp_path_factory):
    from tools.docs.build import build
    output=tmp_path_factory.mktemp('docs')/'site'
    build(ROOT,output)
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(output)))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield 'http://127.0.0.1:'+str(server.server_port)
    server.shutdown();server.server_close();thread.join()

@pytest.fixture
def browser_page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        kwargs={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('PROGRAMGEN_CHROMIUM_PATH'): kwargs['executable_path']=os.environ['PROGRAMGEN_CHROMIUM_PATH']
        browser=p.chromium.launch(**kwargs)
        context=browser.new_context(reduced_motion='reduce',permissions=['clipboard-read','clipboard-write'])
        yield context.new_page()
        browser.close()


@pytest.mark.parametrize('route', ['/', '/zh/', '/guide/', '/zh/guide/'])
def test_theme_defaults_to_light_even_on_dark_system(documentation_site, browser_page, route):
    page = browser_page
    page.emulate_media(color_scheme='dark')
    page.goto(documentation_site + route, wait_until='networkidle')
    assert page.locator('html').get_attribute('data-theme') == 'light'
    assert page.locator('body').evaluate('(el) => getComputedStyle(el).backgroundColor') == 'rgb(255, 255, 255)'
    assert page.locator('[data-theme-option="light"]').get_attribute('aria-pressed') == 'true'
    assert page.locator('.theme-switch svg.lucide-sun,.theme-switch svg.lucide-moon,.theme-switch svg.lucide-airplay').count() == 3


@pytest.mark.parametrize('width', [375, 1440])
def test_theme_choice_persists_and_system_updates_live(documentation_site, browser_page, width):
    page = browser_page
    page.set_viewport_size({'width': width, 'height': 900})
    page.emulate_media(color_scheme='light')
    page.goto(documentation_site + '/zh/guide/', wait_until='networkidle')
    dark = page.get_by_role('button', name='黑夜', exact=True)
    dark.focus()
    page.keyboard.press('Space')
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    assert page.locator('body').evaluate('(el) => getComputedStyle(el).backgroundColor') == 'rgb(18, 18, 18)'
    assert page.locator('meta[name="theme-color"]').get_attribute('content') == '#121212'
    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
    assert page.locator('.theme-switch').evaluate('''el => {
      const box = el.getBoundingClientRect(), header = el.closest('header').getBoundingClientRect();
      return box.top >= header.top && box.bottom <= header.bottom;
    }''')
    page.reload(wait_until='networkidle')
    assert page.locator('[data-theme-option="dark"]').get_attribute('aria-pressed') == 'true'
    page.locator('[data-language-link]').click()
    page.wait_for_url('**/guide/**')
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    page.get_by_role('button', name='System', exact=True).click()
    assert page.locator('html').get_attribute('data-theme') == 'light'
    page.emulate_media(color_scheme='dark')
    page.wait_for_function('document.documentElement.dataset.theme === "dark"')
    assert page.locator('[data-theme-option="system"]').get_attribute('aria-pressed') == 'true'
    page.get_by_role('button', name='Light', exact=True).click()
    assert page.locator('html').get_attribute('data-theme') == 'light'
    page.emulate_media(color_scheme='light')
    page.emulate_media(color_scheme='dark')
    assert page.locator('html').get_attribute('data-theme') == 'light'


def test_theme_storage_failure_does_not_break_controls(documentation_site, browser_page):
    page = browser_page
    page.add_init_script('''Object.defineProperty(window, 'localStorage', {
      get() { throw new DOMException('Storage disabled', 'SecurityError'); }
    });''')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(documentation_site + '/', wait_until='networkidle')
    assert page.locator('html').get_attribute('data-theme') == 'light'
    page.get_by_role('button', name='Dark', exact=True).click()
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    page.locator('[data-search]').click()
    assert page.locator('#search-dialog').evaluate('(el) => el.open')
    assert not errors


def test_theme_choice_synchronizes_across_tabs(documentation_site, browser_page):
    page = browser_page
    page.goto(documentation_site + '/', wait_until='networkidle')
    other = page.context.new_page()
    other.goto(documentation_site + '/zh/', wait_until='networkidle')
    page.get_by_role('button', name='Dark', exact=True).click()
    other.wait_for_function('document.documentElement.dataset.theme === "dark"')
    assert other.locator('[data-theme-option="dark"]').get_attribute('aria-pressed') == 'true'
    page.evaluate('localStorage.removeItem("programgen-theme")')
    other.wait_for_function('document.documentElement.dataset.theme === "light"')
    other.close()


def test_saved_theme_is_applied_before_body_is_rendered(documentation_site, browser_page):
    page = browser_page
    page.add_init_script('''localStorage.setItem('programgen-theme', 'dark');
      const observer = new MutationObserver(() => {
        if (!document.body) return;
        window.themeAtBody = document.documentElement.dataset.theme;
        observer.disconnect();
      });
      observer.observe(document, {subtree: true, childList: true});''')
    page.goto(documentation_site + '/guide/', wait_until='networkidle')
    assert page.evaluate('window.themeAtBody') == 'dark'

@pytest.mark.parametrize('width',[375,390,768,1440])
def test_bilingual_pages_fit_viewport(documentation_site,browser_page,width):
    page=browser_page;page.set_viewport_size({'width':width,'height':900})
    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    for route in ['/','/zh/','/guide/','/zh/guide/']:
        assert page.goto(documentation_site+route,wait_until='networkidle').status==200
        assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
        # Offscreen lazy images are not requested until the reader approaches them.
        for image in page.locator('img').all():
            image.scroll_into_view_if_needed()
        page.wait_for_function('Array.from(document.images).every(image => image.complete && image.naturalWidth > 0)')
        assert not page.locator('img').evaluate_all('(images)=>images.some(i=>!i.complete||!i.naturalWidth)')
        too_small=page.locator('body').evaluate('''body => [...body.querySelectorAll('*')]
          .filter(node => [...node.childNodes].some(child => child.nodeType === Node.TEXT_NODE && child.textContent.trim())
            && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden')
          .filter(node => parseFloat(getComputedStyle(node).fontSize) < 15.9)
          .map(node => ({tag:node.tagName, size:getComputedStyle(node).fontSize, text:node.textContent.slice(0,50)}))''')
        assert too_small==[]
    assert errors==[]

@pytest.mark.parametrize('initial',['/guide/','/guide/#configuration-and-budgets'])
def test_language_switch_follows_manual_scroll(documentation_site,browser_page,initial):
    page=browser_page;page.goto(documentation_site+initial,wait_until='networkidle')
    page.evaluate("window.scrollTo(0,document.getElementById('quality-and-verification').getBoundingClientRect().top+scrollY-100)")
    page.wait_for_timeout(100)
    assert page.locator('[data-language-link]').get_attribute('href')=='/zh/guide/#quality-and-verification'
    page.locator('[data-language-link]').click()
    page.wait_for_url('**/zh/guide/#quality-and-verification')

def test_search_copy_mobile_menu_and_old_chinese_anchor(documentation_site,browser_page):
    page=browser_page;page.set_viewport_size({'width':390,'height':844})
    page.goto(documentation_site+'/zh/guide/#配置与预算',wait_until='networkidle')
    assert page.url.endswith('#configuration-and-budgets')
    page.locator('[data-search]').click();page.locator('#search-dialog input').fill('并发')
    assert page.locator('.search-results a').count()>0
    page.keyboard.press('Escape')
    assert not page.locator('#search-dialog').evaluate('(dialog)=>dialog.open')
    block=page.locator('.code-block:visible').first
    block.locator('.copy').click()
    assert page.evaluate('navigator.clipboard.readText()')==block.locator('pre code').text_content()
    page.locator('[data-menu-toggle]').click()
    page.locator('.directory-entry[href="/zh/guide/#repository-inputs"]').click()
    assert not page.locator('.docs-menu').evaluate('(menu)=>menu.open')


@pytest.mark.parametrize('route', ['/guide/', '/zh/guide/'])
@pytest.mark.parametrize('width', [390, 1440])
def test_extension_chapter_is_concise_and_navigable(documentation_site, browser_page, route, width):
    page = browser_page
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(documentation_site + route + '#adding-a-mode', wait_until='networkidle')
    assert page.locator('#adding-a-mode').is_visible()
    assert 65 <= page.locator('#adding-a-mode').bounding_box()['y'] <= 145
    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
    assert page.locator('#installed-package,#first-run-time-and-recovery').count() == 0
    for ident, en, zh in [('4-generate-a-forward-task', 'Generate a forward task', '生成 forward 任务'),
                         ('5-try-reverse', 'Generate a reverse task', '生成 reverse 任务')]:
        assert page.locator(f'[id="{ident}"]').text_content().startswith(zh if route.startswith('/zh/') else en)
    summary = page.locator('#agentic-training-handoff').evaluate('''node => {
      let blocks = [], item = node.nextElementSibling;
      while (item && !/^H[23]$/.test(item.tagName)) { blocks.push(item); item = item.nextElementSibling; }
      return {code: blocks.some(item => item.querySelector('pre')), text: blocks.map(item => item.textContent).join(' ')};
    }''')
    assert summary['code'] is False and 'Harbor' in summary['text']
    assert 'agentic' in summary['text']
    page.locator('[data-search]').click()
    page.locator('#search-dialog input').fill('ModeHandler')
    assert page.locator('.search-results a[href$="#adding-a-mode"]').count() == 1


@pytest.mark.parametrize('route,old,target', [
    ('/guide/', 'installed-package', 'your-first-task'),
    ('/guide/', 'first-run-time-and-recovery', 'outputs-and-recovery'),
    ('/zh/guide/', '5-尝试-reverse', '5-try-reverse'),
    ('/zh/guide/', '面向-agentic-训练的任务数据与环境', 'agentic-training-handoff'),
])
def test_retired_heading_links_reach_retained_sections(documentation_site, browser_page, route, old, target):
    page = browser_page
    page.goto(documentation_site + route + '#' + old, wait_until='networkidle')
    assert page.url.endswith('#' + target)
    assert 65 <= page.locator(f'[id="{target}"]').bounding_box()['y'] <= 145

@pytest.mark.parametrize('anchor',['configuration-and-budgets','reverse-gates','forward-gates',
                                   'reverse-task-example','forward-task-example'])
def test_direct_anchor_switches_to_the_matching_section(documentation_site,browser_page,anchor):
    page=browser_page
    page.goto(documentation_site+'/guide/#'+anchor,wait_until='networkidle')
    assert page.locator('[data-language-link]').get_attribute('href')=='/zh/guide/#'+anchor
    page.locator('[data-language-link]').click()
    page.wait_for_url('**/zh/guide/#'+anchor)

@pytest.mark.parametrize('route',['/guide/','/zh/guide/'])
def test_task_files_expand_scroll_and_download_without_changing_navigation(documentation_site,browser_page,route):
    page=browser_page;page.set_viewport_size({'width':390,'height':844})
    page.goto(documentation_site+route+'#forward-task-example',wait_until='networkidle')
    assert page.locator('.task-example').count()==2
    assert page.locator('.instruction-file[open]').count()==0
    example=page.locator('[data-task-mode="forward"]')
    example.locator('.instruction-file > summary').focus()
    page.keyboard.press('Enter')
    viewer=example.locator('.instruction-document')
    assert viewer.is_visible()
    assert viewer.evaluate('(node)=>node.scrollHeight>node.clientHeight')
    assert len(viewer.text_content().split())>3000
    assert viewer.locator('h1,h2,h3').count()==0
    viewer.evaluate('(node)=>node.scrollTop=node.scrollHeight')
    assert viewer.evaluate('(node)=>node.scrollTop')>0
    assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
    for case in json.loads((ROOT/'docs/previews.json').read_text())['cases']:
        response=page.request.get(documentation_site+'/assets/'+case['instruction_file'])
        assert response.status==200
        assert hashlib.sha256(response.body()).hexdigest()==case['instruction_sha256']
    example.locator('.settings-file > summary').click()
    assert example.locator('.settings-file').get_attribute('open') is not None
    assert example.locator('.settings-file code').last.text_content().find('programgen_mode = "forward"')>=0

@pytest.mark.parametrize('route', ['/guide/', '/zh/guide/'])
def test_reverse_preview_shows_export_template_and_links_recorded_evidence(documentation_site, browser_page, route):
    page = browser_page
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(documentation_site + route + '#reverse-task-example', wait_until='networkidle')
    example = page.locator('[data-task-mode="reverse"]')
    example.locator('.instruction-file > summary').click()
    instruction = example.locator('.instruction-document').text_content()
    assert 'Cleanroom Rules' in instruction and 'Any implementation language' in instruction
    assert '1password/typeshare' not in instruction
    assert '0.3.3' not in page.locator('body').text_content()
    example.locator('.task-controls > summary').click()
    archive = example.locator('a[href$="/certified-instruction.md"]')
    assert archive.is_visible()
    response = page.request.get(documentation_site + archive.get_attribute('href'))
    original = ROOT / 'docs/previews/reverse/certified-instruction.md'
    assert response.status == 200 and response.body() == original.read_bytes()
    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')


def test_diagrams_can_be_opened_without_shrinking_their_labels(documentation_site,browser_page):
    from markdown_it import MarkdownIt
    from tools.docs.build import render_markdown, sections
    page=browser_page;page.set_viewport_size({'width':375,'height':900})
    page.goto(documentation_site+'/zh/guide/',wait_until='networkidle')
    # Exercise the diagram renderer even when current guide chapters contain no images.
    source = ROOT / 'README.zh-CN.md'
    preface, _ = sections(source.read_text())
    mapping = {(ROOT / 'docs/assets/programgen-overview-zh.svg').resolve(): '/assets/programgen-overview-zh.svg'}
    rendered, _ = render_markdown(MarkdownIt('commonmark'), preface, source, mapping, ROOT)
    page.locator('main').evaluate('(node, html) => node.innerHTML = html', rendered)
    assert page.locator('.diagram-panel').count() == 1
    for panel in page.locator('.diagram-panel').all():
        panel.locator('summary').click()
        assert panel.locator('.diagram-scroll').evaluate('(node)=>node.scrollWidth>node.clientWidth')
    assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')

@pytest.mark.parametrize('language,home',[('en','/'),('zh-CN','/zh/')])
def test_homepage_slogan_training_data_and_first_run_path(documentation_site,browser_page,language,home):
    page=browser_page
    labels=json.loads((ROOT/'tools/docs/locales.json').read_text())[language]
    page.goto(documentation_site+home,wait_until='networkidle')
    assert page.locator('.hero h1').text_content()==labels['slogan']
    assert page.locator('.site-footer > span').text_content()==labels['slogan']
    assert labels['slogan'] in page.locator('meta[name="description"]').get_attribute('content')
    assert 'agentic' in page.locator('.hero .lead').text_content()
    assert page.locator('.features li').count()==4
    assert len(page.locator('.features ul').evaluate('(node) => getComputedStyle(node).gridTemplateColumns').split()) == 2
    assert page.locator('.workflow-grid li').count()==3
    assert '672971d66a2ef9f85151e53283113f33d642dabd' in page.locator('.first-task pre').text_content()
    assert page.locator('.preview-card').first.evaluate('(node)=>node.getBoundingClientRect().top') < page.locator('.first-task').evaluate('(node)=>node.getBoundingClientRect().top')
    assert 'agentic' in page.locator('.handoff-preview').text_content()


@pytest.mark.parametrize('language,home,guide', [('en', '/', '/guide/'), ('zh-CN', '/zh/', '/zh/guide/')])
@pytest.mark.parametrize('width', [390, 1440])
def test_extension_directions_are_visible_from_home(documentation_site, browser_page, language, home, guide, width):
    page = browser_page
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(documentation_site + home, wait_until='networkidle')
    assert page.locator('.features li').count() == 4
    columns = page.locator('.features ul').evaluate('(node) => getComputedStyle(node).gridTemplateColumns').split()
    assert len(columns) == (1 if width < 850 else 2)
    summary = page.locator('.handoff-preview').text_content()
    assert ('proposed extensions' if language == 'en' else '扩展方案') in summary
    page.locator(f'.handoff-preview a[href="{guide}#extension-directions"]').click()
    page.wait_for_url('**' + guide + '#extension-directions')
    page.wait_for_load_state('networkidle')
    assert page.locator('#extension-directions + .table-wrap tbody tr').count() == 4
    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
    if width < 850:
        assert page.locator('#extension-directions + .table-wrap').evaluate('''node => {
            node.scrollLeft = node.scrollWidth;
            return node.scrollLeft > 0 && node.querySelector('tbody tr td:last-child').getBoundingClientRect().right <= node.getBoundingClientRect().right + 1;
        }''')
    assert page.locator('#design-sources-and-related-work').count() == 0
    page.locator('[data-search]').click()
    page.locator('#search-dialog input').fill('performance' if language == 'en' else '性能')
    assert page.locator('.search-results a[href$="#extension-directions"]').count() == 1


@pytest.mark.parametrize('route,guide', [('/', '/guide/'), ('/zh/', '/zh/guide/'),
                                      ('/guide/', '/guide/'), ('/zh/guide/', '/zh/guide/')])
def test_opening_extension_link_opens_the_full_chapter(documentation_site, browser_page, route, guide):
    page = browser_page
    page.goto(documentation_site + route, wait_until='networkidle')
    if route == guide:
        link = page.locator('#what-the-pipeline-contributes ~ p a[href="#use-and-extend-tasks"]').first
    else:
        link = page.locator(f'.features > p a[href="{guide}#use-and-extend-tasks"]')
    assert link.count() == 1
    link.click()
    page.wait_for_url('**' + guide + '#use-and-extend-tasks')
    page.wait_for_load_state('networkidle')
    assert 65 <= page.locator('#use-and-extend-tasks').bounding_box()['y'] <= 145

@pytest.mark.parametrize('route,query,anchor',[
    ('/zh/guide/','workers','concurrency-and-execution-limits'),
    ('/guide/','并发','concurrency-and-execution-limits'),
    ('/zh/guide/','difficulty','feature-scope-and-difficulty'),
])
def test_search_synonyms_find_precise_sections(documentation_site,browser_page,route,query,anchor):
    page=browser_page;page.goto(documentation_site+route,wait_until='networkidle')
    page.locator('[data-search]').click();page.locator('#search-dialog input').fill(query)
    assert page.locator(f'.search-results a[href$="#{anchor}"]').count()==1
    page.locator(f'.search-results a[href$="#{anchor}"]').click()
    assert page.url.endswith('#'+anchor)

@pytest.mark.parametrize('route',['/guide/','/zh/guide/'])
def test_instruction_contents_expansion_and_section_link(documentation_site,browser_page,route):
    page=browser_page;page.set_viewport_size({'width':390,'height':844})
    page.goto(documentation_site+route+'#forward-task-example',wait_until='networkidle')
    example=page.locator('[data-task-mode="forward"]')
    example.locator('.instruction-file > summary').click()
    example.locator('.instruction-toc > summary').click()
    viewer=example.locator('.instruction-document')
    example.locator('.instruction-toc a').nth(3).click()
    assert viewer.evaluate('(node)=>node.scrollTop')>0
    example.locator('[data-expand-instruction]').click()
    assert viewer.evaluate('(node)=>node.scrollHeight<=node.clientHeight+1')
    example.locator('[data-expand-instruction]').click()
    assert viewer.evaluate('(node)=>node.scrollHeight>node.clientHeight')
    page.locator('#forward-task-example .heading-link').click()
    assert (page.evaluate('navigator.clipboard.readText()')).endswith('#forward-task-example')

@pytest.mark.parametrize('route',['/','/zh/'])
def test_homepage_has_readable_mode_choices_and_command_context(documentation_site,browser_page,route):
    page=browser_page;page.goto(documentation_site+route,wait_until='networkidle')
    assert page.locator('.mode-overview article').count()==2
    assert 'programgen-work/' in page.locator('.command-context').inner_text()
    assert page.locator('.quality-preview table').count()==0
    for link in page.locator('.hero .actions a').all():
        response=page.request.get(documentation_site+link.get_attribute('href').split('#')[0])
        assert response.status==200


def test_deep_link_opens_at_target_without_a_long_initial_scroll(documentation_site,browser_page):
    page=browser_page;page.emulate_media(reduced_motion='no-preference')
    page.goto(documentation_site+'/zh/guide/#forward-task-example',wait_until='networkidle')
    target=page.locator('#forward-task-example').bounding_box()
    assert 65 <= target['y'] <= 145
    assert page.locator('[data-language-link]').get_attribute('href')=='/guide/#forward-task-example'


@pytest.mark.parametrize('width',[375,768,1440])
@pytest.mark.parametrize('route',['/','/zh/','/guide/','/zh/guide/'])
def test_complete_directory_replaces_partial_header_links(documentation_site,browser_page,width,route):
    page=browser_page;page.set_viewport_size({'width':width,'height':900})
    page.goto(documentation_site+route,wait_until='networkidle')
    assert page.locator('.header-nav,.page-toc').count()==0
    assert page.locator('.docs-menu').count()==1
    toggle=page.locator('[data-menu-toggle]')
    toggle.focus();page.keyboard.press('Enter')
    assert page.locator('.docs-menu').evaluate('(menu)=>menu.open')
    entries=page.locator('.directory-entry')
    assert entries.count()==8
    assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
    assert page.locator('.directory-panel').bounding_box()['x']>=0
    page.keyboard.press('Escape')
    assert not page.locator('.docs-menu').evaluate('(menu)=>menu.open')
    assert toggle.evaluate('(node)=>node===document.activeElement')
    toggle.click()
    entries.last.click()
    assert page.url.endswith('#troubleshooting')
    assert not page.locator('.docs-menu').evaluate('(menu)=>menu.open')
    if width>850:
        assert page.locator('.sidebar [data-chapter]').count()==8
        page.wait_for_function("document.querySelector('.chapter-group.active')?.dataset.chapter === 'troubleshooting'")
        assert page.locator('.chapter-group.active').get_attribute('data-chapter')=='troubleshooting'


def test_sidebar_keeps_modes_at_their_document_level(documentation_site,browser_page):
    page=browser_page;page.set_viewport_size({'width':1440,'height':1000})
    page.goto(documentation_site+'/guide/#choose-a-mode',wait_until='networkidle')
    chapter=page.locator('[data-chapter="understand-programgen"]')
    assert chapter.evaluate('(node)=>node.open')
    assert chapter.locator('a[href="#choose-a-mode"]').is_visible()
    assert chapter.locator('a[href="#choose-a-mode"]').get_attribute('aria-current')=='location'
    assert page.locator('.sidebar nav > details').count()==8
    assert len(page.locator('.docs-layout').evaluate('(node)=>getComputedStyle(node).gridTemplateColumns').split())==2


def test_directory_works_without_javascript(documentation_site,browser_page):
    context=browser_page.context.browser.new_context(java_script_enabled=False,viewport={'width':390,'height':844})
    page=context.new_page();page.goto(documentation_site+'/zh/',wait_until='networkidle')
    page.locator('[data-menu-toggle]').click()
    page.locator('.directory-entry[href="/zh/guide/#task-previews"]').click()
    assert page.url.endswith('/zh/guide/#task-previews')
    context.close()

@pytest.mark.parametrize('language,route',[('en','/'),('zh-CN','/zh/')])
def test_home_preview_goals_match_readme_data(documentation_site,browser_page,language,route):
    page=browser_page;page.goto(documentation_site+route,wait_until='networkidle')
    snapshots=json.loads((ROOT/'docs/previews.json').read_text())
    for case in snapshots['cases']:
        card=page.locator(f'.preview-card[data-preview-mode="{case["mode"]}"]')
        assert card.locator('p').text_content()==case['readme_goal'][language]


@pytest.mark.parametrize('route', ['/', '/zh/'])
@pytest.mark.parametrize('width', [320, 390, 551, 600, 640, 641, 768, 850, 851, 1024, 1440])
def test_slogan_uses_at_most_three_lines(documentation_site, browser_page, route, width):
    page = browser_page
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(documentation_site + route, wait_until='networkidle')
    lines = page.locator('.hero h1').evaluate('''heading => {
      const walker = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT), range = document.createRange(), tops = new Set();
      while (walker.nextNode()) {
        const text = walker.currentNode;
        for (let i = 0; i < text.length; i++) {
          if (!text.textContent[i].trim()) continue;
          range.setStart(text, i); range.setEnd(text, i + 1);
          tops.add(Math.round(range.getBoundingClientRect().top));
        }
      }
      return tops.size;
    }''')
    assert 1 <= lines <= 3
    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')


@pytest.mark.parametrize('route', ['/', '/zh/'])
@pytest.mark.parametrize('width', [390, 1440])
def test_home_examples_are_first_and_entry_points_stay_concise(documentation_site, browser_page, route, width):
    page = browser_page
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(documentation_site + route, wait_until='networkidle')
    assert page.locator('main > section').nth(1).get_attribute('id') == 'examples'
    assert page.locator('.home-examples').bounding_box()['y'] < (1250 if width < 850 else 800)
    assert page.locator('.hero code').count() == 0
    assert page.locator('.handoff-preview article').count() == 3
    assert page.locator('.handoff-preview code').count() == 0
    assert page.locator('.quality-preview').evaluate('(el) => !el.open')
    page.locator('.quality-preview summary').click()
    assert page.locator('.quality-preview li').count() == 3
    if route == '/zh/' and width == 390:
        page.locator('.quality-preview summary').click()
        assert page.evaluate('document.documentElement.scrollHeight') < 6000


@pytest.mark.parametrize('route,other', [('/', '/zh/guide/'), ('/zh/', '/guide/')])
@pytest.mark.parametrize('mode', ['reverse', 'forward'])
@pytest.mark.parametrize('part', ['instruction', 'verification'])
def test_preview_actions_open_the_requested_file_or_record(documentation_site, browser_page, route, other, mode, part):
    page = browser_page
    page.goto(documentation_site + route, wait_until='networkidle')
    page.locator(f'.preview-card a[href$="#{mode}-{part}"]').click()
    page.wait_for_load_state('networkidle')
    target = page.locator(f'#{mode}-{part}')
    assert target.evaluate('(el) => el.open')
    assert 65 <= target.bounding_box()['y'] <= 145
    page.locator('[data-language-link]').click()
    page.wait_for_url('**' + other + f'#{mode}-{part}')
    assert page.locator(f'#{mode}-{part}').evaluate('(el) => el.open')


@pytest.mark.parametrize('route,limit', [('/guide/', 640), ('/zh/guide/', 680)])
def test_guide_prose_has_a_reading_measure_and_wide_code(documentation_site, browser_page, route, limit):
    page = browser_page
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.goto(documentation_site + route, wait_until='networkidle')
    assert page.locator('.guide > p').evaluate_all('(items) => Math.max(...items.map(el => el.clientWidth))') <= limit
    assert page.locator('.guide .code-block').first.bounding_box()['width'] > limit


def test_mobile_directory_tracks_the_current_chapter(documentation_site, browser_page):
    page = browser_page
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(documentation_site + '/zh/guide/#configuration-and-budgets', wait_until='networkidle')
    assert page.locator('[data-current-chapter]').is_visible()
    assert '配置与预算' in page.locator('[data-current-chapter]').text_content()
    page.locator('[data-menu-toggle]').click()
    current = page.locator('.directory-entry[aria-current="location"]')
    assert current.get_attribute('href').endswith('#configuration-and-budgets')
    current.click()
    assert not page.locator('.docs-menu').evaluate('(el) => el.open')
