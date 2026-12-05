"""Idempotent local credit, shared by the native WAP recharge handler and tests."""
from urllib.parse import urlsplit,parse_qs
from content import catalogue


def redeem(store,url):
    args=parse_qs(urlsplit(url).query)
    nonce=args.get('order',[''])[0]
    user=args.get('tdusrname',[''])[0]
    with store.transaction() as db:
        order=db.execute('SELECT * FROM recharge WHERE nonce=? AND user=?',(nonce,user)).fetchone()
        if not order:
            return b'prompt=<pmg>Invalid local orderEND'
        if order['status']=='pending':
            db.execute("UPDATE recharge SET status='paid' WHERE nonce=?",(nonce,))
            db.execute('UPDATE town_state SET yuan=yuan+?,paid=paid+? WHERE user=? AND slot=?',
                       (order['credit']+order['bonus'],order['credit'],user,order['slot']))
            paid=db.execute('SELECT paid FROM town_state WHERE user=? AND slot=?',(user,order['slot'])).fetchone()[0]
            vip=sum(paid>=v['vip_at'] for v in catalogue()['commerce'].values())
            db.execute('UPDATE town_state SET vip=? WHERE user=? AND slot=?',(vip,user,order['slot']))
        balance=db.execute('SELECT yuan FROM town_state WHERE user=? AND slot=?',(user,order['slot'])).fetchone()[0]
    return ('prompt=<pmg>本地充值完成，元宝 '+str(balance)+'END').encode()
