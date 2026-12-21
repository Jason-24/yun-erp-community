"""Import a CEL source workbook into this installation, optionally enabling supported routes."""
import argparse
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import db
from services import cel_pricing_service as cel


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--label')
    parser.add_argument('--activate',action='store_true')
    parser.add_argument('--ack-exclusions',action='store_true',help='Explicitly acknowledge listed unsupported/conflicting routes')
    parser.add_argument('--backup',action='store_true')
    args=parser.parse_args()
    raw=args.source.read_bytes()
    if args.backup and Path(db.DB_PATH).exists():
        backup=Path(db.DB_PATH).parent/'backups'/('before-cel-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.db')
        backup.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(db.DB_PATH) as source,sqlite3.connect(backup) as dest:source.backup(dest)
        print('Database backup:',backup)
    db.init_db()
    imported=cel.import_version(raw,args.source.name,args.label)
    version=imported['version']
    print('Version:',version['id'],version['label'],'status:',version['status'])
    print('Supported routes:',version['payload']['enabledCount'])
    for item in version['payload']['exclusions']:print('Excluded:',item['source'],item['reason'])
    if args.activate:
        enabled=cel.activate_version(version['id'],imported['diff']['baseVersionId'],args.ack_exclusions,note='本机接入 CEL 资费；仅启用已确认模板规则，冲突和其他地区线路保留排除说明')
        print('Enabled:',enabled['id'],enabled['effective_at'])
