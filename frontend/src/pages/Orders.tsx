import { useCallback, useEffect, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { Order } from '../api/types';
import { useToast } from '../hooks/useToast';
import { EmptyState, PlateTag } from '../components/Ui';
import { IconAlipay, IconWechat } from '../components/Icons';
import { fmtFull, money, orderStatus } from '../utils/format';

const STATUS_TABS = [
  { key: '', label: '全部' },
  { key: 'PAID', label: '已支付' },
  { key: 'PENDING', label: '待支付' },
  { key: 'EXPIRED', label: '已超时' },
];

export function Orders() {
  const { push } = useToast();
  const [status, setStatus] = useState('');
  const [channel, setChannel] = useState('');
  const [items, setItems] = useState<Order[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 15;

  const load = useCallback(async () => {
    try {
      const res = await api.orders({ status, channel, page, page_size: pageSize });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      if (err instanceof ApiError && err.status !== 401) push(err.message, 'error');
    }
  }, [status, channel, page, push]);

  useEffect(() => {
    load();
  }, [load]);

  const paidTotal = items.filter((item) => item.status === 'PAID').reduce((sum, item) => sum + item.amount_cents, 0);

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">收费流水</h2>
          <div className="page-desc">
            共 {total} 笔订单 · 当前页已支付合计 ¥{money(paidTotal)}
          </div>
        </div>
        <div className="row wrap">
          <div className="tabs">
            {STATUS_TABS.map((item) => (
              <button
                key={item.key}
                className={`tab${status === item.key ? ' active' : ''}`}
                onClick={() => {
                  setStatus(item.key);
                  setPage(1);
                }}
              >
                {item.label}
              </button>
            ))}
          </div>
          <select
            className="select"
            style={{ width: 140 }}
            value={channel}
            onChange={(e) => {
              setChannel(e.target.value);
              setPage(1);
            }}
          >
            <option value="">全部渠道</option>
            <option value="WECHAT">微信支付</option>
            <option value="ALIPAY">支付宝</option>
          </select>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>订单号</th>
                <th>车牌</th>
                <th>渠道</th>
                <th>计费时长</th>
                <th>金额</th>
                <th>状态</th>
                <th>创建时间</th>
                <th>支付时间</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const meta = orderStatus(item.status);
                return (
                  <tr key={item.order_no} style={{ cursor: 'default' }}>
                    <td className="mono small">{item.order_no}</td>
                    <td>
                      <PlateTag plate={item.plate_no} />
                    </td>
                    <td>
                      <span className="row" style={{ gap: 6 }}>
                        <span
                          className="channel-mark"
                          style={{ width: 20, height: 20, background: item.channel === 'ALIPAY' ? '#1677FF' : '#07C160', borderRadius: 5 }}
                        >
                          {item.channel === 'ALIPAY' ? <IconAlipay size={12} /> : <IconWechat size={12} />}
                        </span>
                        {item.channel_label}
                      </span>
                    </td>
                    <td>{Math.max(1, Math.round(item.billed_minutes / 60))} 小时</td>
                    <td className="strong">¥{item.amount_yuan.toFixed(2)}</td>
                    <td>
                      <span className={`badge ${meta.cls}`}>{meta.text}</span>
                    </td>
                    <td className="mono small">{fmtFull(item.created_at)}</td>
                    <td className="mono small">{item.paid_at ? fmtFull(item.paid_at) : '—'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!items.length && <EmptyState text="暂无订单数据" />}
        <div className="spread" style={{ padding: '12px 16px' }}>
          <span className="small dim">第 {page} 页</span>
          <div className="row">
            <button className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              上一页
            </button>
            <button className="btn btn-sm" disabled={page * pageSize >= total} onClick={() => setPage((p) => p + 1)}>
              下一页
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
