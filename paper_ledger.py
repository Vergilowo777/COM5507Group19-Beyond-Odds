#!/usr/bin/env python3
"""Immutable-forward-only research paper trading ledger. No wallet integration/order placement.

All P&L is hypothetical, using user-provided timestamped ask quotes. The ESPN final
is a result proxy; always verify Polymarket's actual resolution separately.
"""
import argparse
import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def utcnow():
    return datetime.now(timezone.utc)


def asutc(s):
    dt = datetime.fromisoformat(s.replace('Z','+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Timestamp must include UTC offset or Z')
    return dt.astimezone(timezone.utc)


def open_db(path):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(p)
    con.execute('''CREATE TABLE IF NOT EXISTS paper_trades (
      id TEXT PRIMARY KEY, recorded_at_utc TEXT, strategy TEXT, strategy_version TEXT,
      game_id TEXT, selected_abbr TEXT, tipoff_utc TEXT, quote_utc TEXT,
      source TEXT, ask REAL, shares REAL, fee_per_share REAL, slippage_per_share REAL,
      assumed_cost REAL, status TEXT, result_source TEXT, winner_abbr TEXT,
      assumed_payout REAL, hypothetical_pnl REAL, hypothetical_roi_pct REAL
    )''')
    con.commit()
    return con


def create(con,args):
    if not 0 < args.ask < 1: raise ValueError('Ask price must be between 0 and 1')
    if args.shares <= 0: raise ValueError('Shares must be positive')
    now=utcnow(); quote=asutc(args.quote_utc); tipoff=asutc(args.tipoff_utc)
    if quote>now: raise ValueError('Cannot record a quote from the future')
    if not quote<tipoff or not now<tipoff: raise ValueError('Signals must be registered before tipoff (no retrospective entries)')
    age=(now-quote).total_seconds()
    if age<0 or age>300: raise ValueError(f'Quote age {age:.0f} sec exceeds 300-second maximum')
    fee_per_share=args.fee_rate * args.ask*(1-args.ask) # current category-level example; verify actual market fee
    unit=args.ask+fee_per_share+args.slippage
    if unit >= 1: raise ValueError('Cost >= $1 payout; record as NO-TRADE instead')
    ident=uuid4().hex[:12]
    con.execute('''INSERT INTO paper_trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(
        ident,now.isoformat(),args.strategy,args.strategy_version,args.game_id,args.selected_abbr.upper(),tipoff.isoformat(),quote.isoformat(),
        args.source,args.ask,args.shares,fee_per_share,args.slippage,args.shares*unit,'OPEN',None,None,None,None,None))
    con.commit()
    print(f'Paper-only signal recorded {ident} | assumed cost={args.shares*unit:.4f}; NO real trade submitted')


def settle(con,args):
    # Do not rewrite past signals; settles only OPEN rows using latest saved ESPN final scoreboard snapshot.
    espn=sqlite3.connect(args.espn_db)
    rows=con.execute("SELECT * FROM paper_trades WHERE status='OPEN'").fetchall()
    espn.row_factory=sqlite3.Row
    count=0
    for r in rows:
        trade_id, game_id, selected, shares, cost = r[0],r[4],r[5],r[10],r[13]
        game=espn.execute('''SELECT * FROM game_snapshots WHERE game_id=? ORDER BY observed_utc DESC LIMIT 1''',(game_id,)).fetchone()
        if game is None or game['state']!='post': continue
        h,a=game['home_score'],game['away_score']
        if h is None or a is None or h==a: continue
        winner=game['home_abbr'] if h>a else game['away_abbr']
        if selected not in (game['home_abbr'],game['away_abbr']): continue
        payout=shares if winner==selected else 0.0
        pnl=payout-cost
        roi=100*pnl/cost if cost else None
        con.execute('''UPDATE paper_trades SET status='ESPN_FINAL_PROXY',result_source=?,winner_abbr=?,assumed_payout=?,hypothetical_pnl=?,hypothetical_roi_pct=? WHERE id=? AND status='OPEN' ''',('ESPN scoreboard final (verify market settlement)',winner,payout,pnl,roi,trade_id))
        count+=1
    con.commit();espn.close()
    print(f'Updated {count} paper records using ESPN final scores (NOT Polymarket verified settlement).')


def report(con,args):
    con.row_factory=sqlite3.Row
    rows=[dict(x) for x in con.execute('SELECT * FROM paper_trades ORDER BY recorded_at_utc')]
    if not rows:
        print('No records yet.');return
    dest=Path(args.output);dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    done=[x for x in rows if x['status']=='ESPN_FINAL_PROXY']
    gross=sum(float(x['hypothetical_pnl']) for x in done)
    print(f'Records={len(rows)} | ESPN-final-proxy={len(done)} | hypothetical net P&L={gross:.4f} USDC | CSV={dest}')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--db',default='data/paper_ledger.sqlite')
    subs=ap.add_subparsers(dest='cmd',required=True)
    cr=subs.add_parser('new',help='Save pregame paper signal; never submits an order')
    cr.add_argument('--strategy',required=True)
    cr.add_argument('--strategy-version',required=True)
    cr.add_argument('--game-id',required=True)
    cr.add_argument('--selected-abbr',required=True)
    cr.add_argument('--tipoff-utc',required=True)
    cr.add_argument('--quote-utc',required=True)
    cr.add_argument('--source',required=True,help='Source reference: token/book snapshot file, etc.')
    cr.add_argument('--ask',type=float,required=True)
    cr.add_argument('--shares',type=float,default=10)
    cr.add_argument('--fee-rate',type=float,default=0.05,help='Hypothetical sports taker fee; check market-specific fee')
    cr.add_argument('--slippage',type=float,default=0.005,help='Additional cost per share')
    st=subs.add_parser('settle')
    st.add_argument('--espn-db',default='data/espn_live.sqlite')
    re=subs.add_parser('report')
    re.add_argument('--output',default='data/paper_trade_report.csv')
    args=ap.parse_args()
    con=open_db(args.db)
    try:
        if args.cmd=='new':create(con,args)
        elif args.cmd=='settle':settle(con,args)
        else:report(con,args)
    finally:con.close()

if __name__=='__main__':main()
