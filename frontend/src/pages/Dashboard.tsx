import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import type { Overview, RevenuePoint } from '../api/types';
import { useLiveContext } from '../hooks/LiveContext';
import { useToast } from '../hooks/useToast';
import { EventFeed } from '../components/EventFeed';
import { GateVisual } from '../components/GateVisual';
import { StatCard } from '../components/Ui';
import { IconBolt, IconCar, IconClock, IconMoney, IconRefresh, IconReceipt, IconScan } from '../components/Icons';
import { money } from '../utils/format';

export function Dashboard() {
  const live = useLiveContext();
  const { push } = useToast();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [revenue, setRevenue] = useState<RevenuePoint[]>([]);
  const [hourly, setHourly] = useState<{ hour: string; count: number }[]>([]);
  const [demoRunning, setDemoRunning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [ov, rev, hr] = await Promise.all([api.overview(), api.revenue(7), api.hourly()]);
      setOverview(ov);
      setRevenue(rev.series);
      setHourly(hr.hours);
    } catch (err) {
      if (err instanceof ApiError && err.status !== 401) push(err.message, 'error');
    }
  }, [push]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (live.overview) setOverview(live.overview);
  }, [live.overview]);

  const gates = live.gates.length ? live.gates : overview?.gates ?? [];
  const gateIn = gates.find((g) => g.code === 'GATE-IN');
  const gateOut = gates.find((g) => g.code === 'GATE-OUT');

  const runDemo = async () => {
    setDemoRunning(true);
    try {
      const result = await api.simCycle({ park_minutes: 137, channel: 'WECHAT' });
      push(`演示完成：${result.plate_no} 停车 ${result.fee.duration_text}，收费 ${result.fee.amount_yuan} 元`, 'success');
      await load();
    } catch (err) {
      push(err instanceof ApiError ? err.message : '演示执行失败', 'error');
    } finally {
      setDemoRunning(false);
    }
  };

  const maxRevenue = Math.max(...revenue.map((r) => r.amount_yuan), 1);
  const maxHour = Math.max(...hourly.map((h) => h.count), 1);
  const occupancy = overview?.occupancy_rate ?? 0;

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">车场实时运营</h2>
          <div className="page-desc">
            {overview ? `${overview.available}/${overview.capacity} 个车位可用 · 计费标准 ${overview.rate_text}` : '正在加载车场数据…'}
          </div>
        </div>
        <div className="row">
          <button className="btn" onClick={load}>
            <IconRefresh size={15} />
            刷新
          </button>
          <button className="btn btn-primary" onClick={runDemo} disabled={demoRunning}>
            <IconBolt size={15} />
            {demoRunning ? '演示执行中…' : '一键演示全流程'}
          </button>
        </div>
      </div>

      <div className="grid-kpi">
        <StatCard
          label="今日收入"
          value={`¥${overview ? overview.revenue_today_yuan.toFixed(2) : '—'}`}
          icon={<IconMoney />}
          foot={`${overview?.orders_today ?? 0} 笔已完成支付`}
        />
        <StatCard
          label="在场车辆"
          value={overview?.occupied ?? '—'}
          unit={`/${overview?.capacity ?? 120}`}
          icon={<IconCar />}
          tone="teal"
          foot={`占用率 ${occupancy}%`}
        />
        <StatCard
          label="今日入场"
          value={overview?.entries_today ?? '—'}
          unit="车次"
          icon={<IconReceipt />}
          tone="amber"
          foot={`空闲车位 ${overview?.available ?? '—'} 个`}
        />
        <StatCard
          label="平均停车时长"
          value={overview ? Math.round(overview.avg_duration_minutes) : '—'}
          unit="分钟"
          icon={<IconClock />}
          tone="green"
          foot="基于今日已结算订单"
        />
      </div>

      <div className="grid-2">
        <div className="stack">
          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">近 7 日收费趋势</div>
                <div className="card-sub">单位：元 · 数据来自已完成支付的订单</div>
              </div>
              <span className="badge badge-blue">
                合计 ¥{money(revenue.reduce((sum, item) => sum + item.amount_cents, 0))}
              </span>
            </div>
            <div className="card-body">
              <div className="bars" style={{ height: 168 }}>
                {revenue.map((item) => (
                  <div className="bar-col" key={item.date}>
                    <div className="small mono dim">{item.amount_yuan > 0 ? item.amount_yuan.toFixed(0) : ''}</div>
                    <div
                      className={`bar${item.amount_yuan === 0 ? ' muted' : ''}`}
                      style={{ height: `${Math.max(3, (item.amount_yuan / maxRevenue) * 118)}px` }}
                      title={`${item.date} · ¥${item.amount_yuan.toFixed(2)} · ${item.orders} 笔`}
                    />
                    <div className="bar-label">{item.date.slice(5)}</div>
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">今日入场时段分布</div>
                <div className="card-sub">按小时统计入场车次，用于配置岗亭人力</div>
              </div>
              <span className="badge badge-gray">峰值 {maxHour} 车次</span>
            </div>
            <div className="card-body">
              <div className="bars" style={{ height: 118 }}>
                {hourly.map((item) => (
                  <div className="bar-col" key={item.hour}>
                    <div
                      className={`bar${item.count === 0 ? ' muted' : ''}`}
                      style={{ height: `${Math.max(2, (item.count / maxHour) * 82)}px` }}
                      title={`${item.hour}:00 · ${item.count} 车次`}
                    />
                    {Number(item.hour) % 4 === 0 && <div className="bar-label">{item.hour}</div>}
                  </div>
                ))}
              </div>
            </div>
          </section>
        </div>

        <div className="stack">
          <section className="card">
            <div className="card-head">
              <div className="card-title">出入口道闸</div>
              <Link to="/exit" className="btn btn-sm btn-ghost">
                去出口终端
              </Link>
            </div>
            <div className="card-body stack" style={{ gap: 18 }}>
              <GateVisual gate={gateIn} compact bus={false} />
              <div className="divider" style={{ margin: 0 }} />
              <GateVisual gate={gateOut} compact bus={false} />
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">实时事件流</div>
                <div className="card-sub">识别、缴费、抬杆动作全量留痕</div>
              </div>
              <span className={`live-pill${live.connected ? '' : ' off'}`}>
                <span className="live-dot" />
                {live.connected ? 'LIVE' : 'OFF'}
              </span>
            </div>
            <EventFeed events={live.events.slice(0, 12)} empty="等待业务事件…" />
          </section>

          <section className="card">
            <div className="card-body" style={{ display: 'flex', gap: 12 }}>
              <Link to="/entry" className="btn btn-block">
                <IconScan size={15} />
                入口识别
              </Link>
              <Link to="/vision" className="btn btn-block">
                图像实验台
              </Link>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
