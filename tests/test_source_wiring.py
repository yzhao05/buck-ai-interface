"""Check references that can escape normal numerical/API tests."""
import ast
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]


def test_html_assets_and_literal_dom_references_exist():
    html=(ROOT/'frontend/index.html').read_text(encoding='utf-8')
    elements=re.findall(r'\sid="([^"]+)"',html)
    ids=set(elements)
    assert len(ids)==len(elements), 'Duplicate DOM id'
    for targets in re.findall(r'\s(?:for|list|aria-controls|aria-describedby|aria-labelledby)="([^"]+)"',html):
        assert set(targets.split()) <= ids, targets
    packaged={p.relative_to(ROOT/'frontend').as_posix() for p in (ROOT/'frontend').rglob('*') if p.is_file()}
    for asset in re.findall(r'(?:src|href)="\./([^"?]+)',html):
        assert asset in packaged,asset  # Case-sensitive even on Windows.
    scripts=set(re.findall(r'<script[^>]+src="\./([^"?]+)',html))
    for path in (ROOT/'frontend').glob('*.js'):
        assert path.name in scripts,f'Frontend module is not loaded: {path.name}'
        wanted=set(re.findall(r'''\$\(['"]([^'"\n]+)['"]\)''',path.read_text(encoding='utf-8')))
        wanted.update(re.findall(r'''document\.getElementById\(['"]([^'"\n]+)['"]\)''',path.read_text(encoding='utf-8')))
        assert not wanted-ids,(path.name,wanted-ids)


def test_nonideal_reference_image_is_packaged_with_frontend():
    circuit = (ROOT/'frontend/circuit.js').read_text(encoding='utf-8')
    references = re.findall(r'reference\.src\s*=\s*"\./([^"?]+)', circuit)
    assert references == ['buck-with-parasitics.png']
    assert (ROOT/'frontend'/references[0]).read_bytes().startswith(b'\x89PNG\r\n\x1a\n')


def test_relative_backend_imports_exist():
    for path in (ROOT/'backend').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if not isinstance(node,ast.ImportFrom) or not node.level:continue
            base=path.parent
            for _ in range(node.level-1):base=base.parent
            modules=[node.module] if node.module else [alias.name for alias in node.names]
            for module in modules:
                target=base.joinpath(*module.split('.'))
                assert target.with_suffix('.py').is_file() or (target/'__init__.py').is_file(),(path,module)


def test_formula_local_references_point_to_their_actual_sources():
    from backend.knowledge_base.buck import FORMULA_DOCUMENTS
    from build_formula_reference import render
    from posixpath import relpath
    rendered = render()
    for document in FORMULA_DOCUMENTS:
        for source in document['references']:
            if source.get('path'):
                assert (ROOT/source['path']).is_file(), source
                target = relpath(source['path'], 'backend/knowledge_base')
                assert f"[{source['title']}]({target})" in rendered
