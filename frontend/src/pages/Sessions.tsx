import { useCallback, useEffect, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { Fee, Order, Session } from '../api/types';
import { useToast } from '../hooks/useToast';
import { EmptyState, PlateTag } from '../components/Ui';
import { IconClose, IconSearch } from '../components/Icons';
import { fmtFull, fmtTime, money, orderStatus, sessionStatus } from '../utils/format';

const TABS = [
  { key: '', label: '全部' },
  { key: 'PARKED', label: '在场' },
  { key: 'EXITING', label: '待缴费' },
  { key: 'PAID', label: '已缴费' },
  { key: 'EXITED', label: '已离场' },
];

export function Sessions() {
  const { push } = useToast();
  const [tab, setTab] = useState('');
  const [plate, setPlate] = useState('');
  const [items, setItems] = useState<Session[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState<{ session: Session; fee: Fee; orders: Order[] } | null>(null);
  const pageSize = 12;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.sessions({ status: tab, plate: plate.trim() || undefined, page, page_size: pageSize });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      if (err instanceof ApiError && err.status !== 401) push(err.message, 'error');
    } finally {
      setLoading(false);
    }
  }, [tab, plate, page, push]);

  useEffect(() => {
    load();
  }, [load]);

  const openDetail = async (id: string) => {
    try {
      setDetail(await api.session(id));
    } catch (err) {
      push(err instanceof ApiError ? err.message : '加载详情失败', 'error');
    }
  };

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">停车记录</h2>
          <div className="page-desc">共 {total} 条记录 · 支持按状态与车牌检索</div>
        </div>
        <div className="row wrap">
          <div className="search">
            <IconSearch size={15} />
            <input
              className="input"
              placeholder="搜索车牌，如 粤B12345"
              value={plate}
              onChange={(e) => {
                setPlate(e.target.value.toUpperCase());
                setPage(1);
              }}
            />
          </div>
          <div className="tabs">
            {TABS.map((item) => (
              <button
                key={item.key}
                className={`tab${tab === item.key ? ' active' : ''}`}
                onClick={() => {
                  setTab(item.key);
                  setPage(1);
                }}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>车牌号</th>
                <th>车位</th>
                <th>入场时间</th>
                <th>停车时长</th>
                <th>应收</th>
                <th>实收</th>
                <th>状态</th>
                <th>识别来源</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const status = sessionStatus(item.status);
                return (
                  <tr key={item.id} onClick={() => openDetail(item.id)}>
                    <td>
                      <PlateTag plate={item.plate_no} color={item.plate_color} />
                    </td>
                    <td className="mono">{item.spot_no ?? '—'}</td>
                    <td className="mono">{fmtFull(item.entry_time)}</td>
                    <td>{item.status === 'PARKED' || item.status === 'EXITING' ? item.duration_text : item.duration_text}</td>
                    <td className="strong">¥{money(item.amount_cents)}</td>
                    <td>¥{money(item.paid_amount_cents)}</td>
                    <td>
                      <span className={`badge ${status.cls}`}>{status.text}</span>
                    </td>
                    <td>{item.entry_source === 'SIMULATOR' ? '模拟终端' : item.entry_source === 'MANUAL' ? '人工录入' : '摄像头'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!items.length && !loading && <EmptyState text="没有匹配的停车记录" />}

        <div className="spread" style={{ padding: '12px 16px' }}>
          <span className="small dim">
            第 {page} 页 · 每页 {pageSize} 条
          </span>
          <div className="row">
            <button className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
              上一页
            </button>
            <button
              className="btn btn-sm"
              disabled={page * pageSize >= total}
              onClick={() => setPage((p) => p + 1)}
            >
              下一页
            </button>
          </div>
        </div>
      </div>

      {detail && (
        <div className="drawer-mask" onClick={() => setDetail(null)}>
          <div className="drawer" onClick={(e) => e.stopPropagation()}>
            <div className="spread">
              <div>
                <div style={{ fontSize: 18, fontWeight: 700 }}>停车详情</div>
                <div className="small dim mono">{detail.session.id}</div>
              </div>
              <button className="btn btn-icon btn-ghost" onClick={() => setDetail(null)}>
                <IconClose size={18} />
              </button>
            </div>

            <div style={{ margin: '16px 0' }}>
              <PlateTag plate={detail.session.plate_no} color={detail.session.plate_color} />
              <span className={`badge ${sessionStatus(detail.session.status).cls}`} style={{ marginLeft: 8 }}>
                {sessionStatus(detail.session.status).text}
              </span>
            </div>

            <div className="fee-list">
              <div className="fee-row">
                <span className="k">车位</span>
                <span className="v mono">{detail.session.spot_no ?? '—'}</span>
              </div>
              <div className="fee-row">
                <span className="k">入场时间</span>
                <span className="v mono">{fmtFull(detail.session.entry_time)}</span>
              </div>
              <div className="fee-row">
                <span className="k">出场时间</span>
                <span className="v mono">{detail.session.exit_time ? fmtFull(detail.session.exit_time) : '—'}</span>
              </div>
              <div className="fee-row">
                <span className="k">停车时长</span>
                <span className="v">{detail.fee.duration_text}</span>
              </div>
              <div className="fee-row">
                <span className="k">计费金额</span>
                <span className="v">¥{money(detail.session.amount_cents)}</span>
              </div>
              <div className="fee-row">
                <span className="k">实收金额</span>
                <span className="v">¥{money(detail.session.paid_amount_cents)}</span>
              </div>
              <div className="fee-row">
                <span className="k">入场置信度</span>
                <span className="v">{detail.session.entry_confidence ? `${(detail.session.entry_confidence * 100).toFixed(1)}%` : '人工录入'}</span>
              </div>
            </div>

            <div className="grid-2 equal" style={{ marginTop: 16 }}>
              <div>
                <div className="small dim" style={{ marginBottom: 6 }}>
                  入场抓拍
                </div>
                {detail.session.entry_snapshot ? (
                  <img src={detail.session.entry_snapshot} alt="入场抓拍" className="thumb" style={{ width: '100%', height: 110 }} />
                ) : (
                  <div className="empty" style={{ padding: 20 }}>
                    无图片
                  </div>
                )}
              </div>
              <div>
                <div className="small dim" style={{ marginBottom: 6 }}>
                  出场抓拍
                </div>
                {detail.session.exit_snapshot ? (
                  <img src={detail.session.exit_snapshot} alt="出场抓拍" className="thumb" style={{ width: '100%', height: 110 }} />
                ) : (
                  <div className="empty" style={{ padding: 20 }}>
                    无图片
                  </div>
                )}
              </div>
            </div>

            <div className="divider" />
            <div style={{ fontWeight: 600, marginBottom: 8 }}>订单流水</div>
            {detail.orders.length ? (
              <div className="stack" style={{ gap: 8 }}>
                {detail.orders.map((order) => (
                  <div key={order.order_no} className="spread card" style={{ padding: 12 }}>
                    <div>
                      <div className="mono small">{order.order_no}</div>
                      <div className="small dim">
                        {order.channel_label} · {order.status === 'PAID' ? fmtTime(order.paid_at) : fmtTime(order.created_at)}
                      </div>
                    </div>
                    <div style={{ textAlign: 'right' }}>
                      <div className="strong">¥{order.amount_yuan.toFixed(2)}</div>
                      <span className={`badge ${orderStatus(order.status).cls}`}>{orderStatus(order.status).text}</span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="small dim">暂无支付订单</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
