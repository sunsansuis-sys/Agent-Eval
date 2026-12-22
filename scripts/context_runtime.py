"""Resume M11 with the original, hash-checked platform snapshot if one was archived."""
import hashlib
import json
from pathlib import Path
import sys


def configure():
    root = Path(__file__).resolve().parents[1]
    campaign = root / '.local-tmp' / 'n11'
    archive = root / '.local-tmp' / 'n11-runtime'
    if archive.is_dir():
        expected = json.loads((campaign/'manifest.json').read_bytes())['code']
        package = archive / 'eval_platform'
        files = {str(f.relative_to(package)): hashlib.sha256(f.read_bytes()).hexdigest()
                 for f in package.rglob('*.py')}
        if hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() != expected:
            raise RuntimeError('实验平台存档与原始版本不一致，停止续跑')
        # The archived scheduler starts its workers in the same archived project.
        sys.path.insert(0, str(archive))
    from eval_platform import db, catalog, security
    if archive.is_dir() and db.ROOT != archive:
        raise RuntimeError('未加载原始实验平台版本')
    security.ROOT = root
    catalog.PROJECT = root / 'agent_eval'
    from eval_platform import context_campaign
    context_campaign.ROOT = campaign
    context_campaign.configure()
    return context_campaign


if __name__ == '__main__':
    if sys.argv[1:2] != ['resume']:
        sys.exit('此入口只用于续跑')
    module = configure()
    try:
        module.night.main()
    except Exception as exc:
        print('暂停', type(exc).__name__, module.redact(str(exc))[:400], file=sys.stderr)
        sys.exit(2)
