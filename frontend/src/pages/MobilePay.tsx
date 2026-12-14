import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import type { Order } from '../api/types';
import { IconAlipay, IconCheck, IconShield, IconWechat } from '../components/Icons';
import { fmtTime, money } from '../utils/format';

export function MobilePay() {
  const { orderNo = '' } = useParams();
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState('');
  const [paying, setPaying] = useState(false);
  const [paid, setPaid] = useState(false);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    api
      .getOrder(orderNo)
      .then((res) => {
        setOrder(res.order);
        setPaid(res.order.status === 'PAID');
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : '订单加载失败'));
  }, [orderNo]);

  useEffect(() => {
    if (!order || order.status !== 'PENDING') return;
    const tick = () => setSeconds(Math.max(0, Math.floor((new Date(order.expires_at).getTime() - Date.now()) / 1000)));
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [order]);

  const pay = async () => {
    setPaying(true);
    try {
      const res = await api.payOrder(orderNo);
      setOrder(res.order);
      setPaid(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '支付失败，请重试');
    } finally {
      setPaying(false);
    }
  };

  const channelIcon = order?.channel === 'ALIPAY' ? <IconAlipay size={16} /> : <IconWechat size={16} />;
  const channelColor = order?.channel === 'ALIPAY' ? '#1677FF' : '#07C160';

  return (
    <div className="mobile-wrap">
      <div className="phone">
        <div className="phone-head">
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <div>
              <div style={{ fontSize: 12, opacity: 0.75 }}>智慧停车 · 停车费支付</div>
              <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>¥{order ? money(order.amount_cents) : '—'}</div>
            </div>
            <span
              className="row"
              style={{ gap: 6, background: 'rgba(255,255,255,.16)', padding: '5px 10px', borderRadius: 99, fontSize: 12 }}
            >
              {channelIcon}
              {order?.channel_label ?? '支付'}
            </span>
          </div>
        </div>

        <div className="phone-body">
          {error && <div className="badge badge-red" style={{ width: '100%', justifyContent: 'center', padding: 8 }}>{error}</div>}

          {!order && !error && <div className="empty">订单加载中…</div>}

          {order && (
            <>
              <div className="fee-list" style={{ borderTop: 'none', paddingTop: 0 }}>
                <div className="fee-row">
                  <span className="k">车牌号</span>
                  <span className="v mono">{order.plate_no}</span>
                </div>
                <div className="fee-row">
                  <span className="k">停车时长</span>
                  <span className="v">{Math.max(1, Math.round(order.billed_minutes / 60))} 小时</span>
                </div>
                <div className="fee-row">
                  <span className="k">订单号</span>
                  <span className="v mono small">{order.order_no}</span>
                </div>
                <div className="fee-row">
                  <span className="k">创建时间</span>
                  <span className="v mono small">{fmtTime(order.created_at)}</span>
                </div>
              </div>

              {paid ? (
                <div className="success-pop">
                  <div className="success-ring">
                    <IconCheck size={34} />
                  </div>
                  <div style={{ marginTop: 12, fontWeight: 700 }}>支付成功</div>
                  <div className="small dim" style={{ marginTop: 4, textAlign: 'center' }}>
                    出口道闸已抬杆，请缓慢驶离
                    <br />
                    交易号 <span className="mono">{order.trade_no ?? '—'}</span>
                  </div>
                </div>
              ) : (
                <>
                  <div className="row" style={{ justifyContent: 'space-between', margin: '12px 0' }}>
                    <span className="small dim">二维码有效期</span>
                    <span className="countdown">
                      {String(Math.floor(seconds / 60)).padStart(2, '0')}:{String(seconds % 60).padStart(2, '0')}
                    </span>
                  </div>
                  <button
                    className="btn btn-lg btn-block"
                    style={{ background: channelColor, borderColor: channelColor, color: '#fff' }}
                    onClick={pay}
                    disabled={paying || order.status !== 'PENDING'}
                  >
                    {paying ? '支付处理中…' : `确认支付 ¥${money(order.amount_cents)}`}
                  </button>
                  <div className="row small dim" style={{ marginTop: 12, gap: 6, justifyContent: 'center' }}>
                    <IconShield size={13} />
                    本页面为演示环境，点击即模拟第三方支付成功回调
                  </div>
                </>
              )}
            </>
          )}

          <div className="divider" />
          <div className="small dim center">智慧停车无人值守系统 · 24 小时服务</div>
        </div>
      </div>
    </div>
  );
}
