import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { api, ApiError } from '../api/client';
import type { Channel, Fee, Gate, Order, Recognition, Session } from '../api/types';
import { useLiveContext } from '../hooks/LiveContext';
import { useToast } from '../hooks/useToast';
import { GateVisual } from '../components/GateVisual';
import { PlateTag, SectionCard } from '../components/Ui';
import { IconAlipay, IconCamera, IconCheck, IconMoney, IconUpload, IconWechat } from '../components/Icons';
import { fmtTime } from '../utils/format';

type Phase = 'idle' | 'quoted' | 'paid' | 'left';

const CHANNELS: { code: Channel; label: string; color: string; icon: typeof IconWechat }[] = [
  { code: 'WECHAT', label: '微信支付', color: '#07C160', icon: IconWechat },
  { code: 'ALIPAY', label: '支付宝', color: '#1677FF', icon: IconAlipay },
];

export function Exit() {
  const { push } = useToast();
  const live = useLiveContext();
  const fileRef = useRef<HTMLInputElement>(null);

  const [phase, setPhase] = useState<Phase>('idle');
  const [busy, setBusy] = useState(false);
  const [plateInput, setPlateInput] = useState('');
  const [channel, setChannel] = useState<Channel>('WECHAT');
  const [image, setImage] = useState<string | null>(null);
  const [recognition, setRecognition] = useState<Recognition | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [fee, setFee] = useState<Fee | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [gate, setGate] = useState<Gate | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);

  useEffect(() => {
    const gateOut = live.gates.find((g) => g.code === 'GATE-OUT');
    if (gateOut) setGate((prev) => (prev?.state === gateOut.state ? prev : gateOut));
  }, [live.gates]);

  // 二维码有效期倒计时
  useEffect(() => {
    if (!order || order.status !== 'PENDING') {
      setSecondsLeft(0);
      return;
    }
    const tick = () => {
      const diff = Math.max(0, Math.floor((new Date(order.expires_at).getTime() - Date.now()) / 1000));
      setSecondsLeft(diff);
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [order]);

  // 轮询订单状态：兼容手机扫码后在另一台设备完成支付
  useEffect(() => {
    if (phase !== 'quoted' || !order || order.status !== 'PENDING') return;
    const timer = window.setInterval(async () => {
      try {
        const res = await api.getOrder(order.order_no);
        if (res.order.status === 'PAID') {
          setOrder(res.order);
          setPhase('paid');
          push('支付成功，出口道闸已抬杆', 'success');
        }
      } catch {
        /* 忽略轮询失败 */
      }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [phase, order, push]);

  const applyQuote = useCallback(
    (res: {
      recognition: Recognition;
      session: Session;
      fee: Fee;
      payable: boolean;
      order: Order | null;
      gate: Gate | null;
      images: { raw?: string; annotated?: string };
    }) => {
      setImage(res.images.annotated || res.images.raw || null);
      setRecognition(res.recognition);
      setSession(res.session);
      setFee(res.fee);
      setOrder(res.order);
      if (res.gate) setGate(res.gate);
      setPhase(res.payable ? 'quoted' : 'paid');
      if (!res.payable) push('本次停车免费，出口已抬杆', 'success');
    },
    [push],
  );

  const scan = async () => {
    setBusy(true);
    try {
      const res = await api.simExit({
        plate_no: plateInput.trim() || undefined,
        channel,
        auto_pay: false,
      });
      applyQuote(res);
    } catch (err) {
      push(err instanceof ApiError ? err.message : '识别失败', 'error');
    } finally {
      setBusy(false);
    }
  };

  const upload = async (file: File) => {
    setBusy(true);
    try {
      const form = new FormData();
      form.append('image', file);
      form.append('channel', channel);
      const res = await api.exitRecognize(form);
      applyQuote(res);
    } catch (err) {
      push(err instanceof ApiError ? err.message : '识别失败', 'error');
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const switchChannel = async (next: Channel) => {
    setChannel(next);
    if (!session || phase !== 'quoted') return;
    try {
      const res = await api.createOrder(session.id, next);
      setOrder(res.order);
    } catch (err) {
      push(err instanceof ApiError ? err.message : '切换支付方式失败', 'error');
    }
  };

  const pay = async () => {
    if (!order) return;
    setBusy(true);
    try {
      const res = await api.payOrder(order.order_no);
      setOrder(res.order);
      setSession(res.session);
      setGate(res.gate);
      setPhase('paid');
      push('支付成功，出口道闸抬杆中', 'success');
    } catch (err) {
      push(err instanceof ApiError ? err.message : '支付失败', 'error');
    } finally {
      setBusy(false);
    }
  };

  const vehiclePassed = async () => {
    try {
      const res = await api.gatePassed('GATE-OUT', session?.plate_no);
      setGate(res.gate);
      setPhase('left');
      push('车辆已驶离，出口回杆完成，车位已释放', 'success');
    } catch (err) {
      push(err instanceof ApiError ? err.message : '操作失败', 'error');
    }
  };

  const reset = () => {
    setPhase('idle');
    setSession(null);
    setFee(null);
    setOrder(null);
    setRecognition(null);
    setImage(null);
    setPlateInput('');
  };

  const gateOpen = gate?.state === 'OPEN' || gate?.state === 'OPENING';
  const stepIndex = phase === 'idle' ? 0 : phase === 'quoted' ? 2 : 3;

  const countdownText = useMemo(() => {
    if (!order || order.status !== 'PENDING') return '';
    const m = Math.floor(secondsLeft / 60);
    const s = secondsLeft % 60;
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }, [order, secondsLeft]);

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">出口无人值守终端</h2>
          <div className="page-desc">再次识别车牌 → 按时长计费 → 扫码支付 → 抬杆放行 → 地感回杆</div>
        </div>
        <div className="steps">
          {['识别车牌', '生成账单', '扫码支付', '抬杆离场'].map((label, index) => (
            <div key={label} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span
                className={`step${index === stepIndex ? ' active' : ''}${
                  (phase === 'paid' || phase === 'left' ? index <= 2 : index < stepIndex) ? ' done' : ''
                }`}
              >
                <span className="step-num">{index < stepIndex || phase === 'paid' || phase === 'left' ? '✓' : index + 1}</span>
                {label}
              </span>
              {index < 3 && <span className="step-line" />}
            </div>
          ))}
        </div>
      </div>

      <div className="grid-2">
        <div className="stack">
          <SectionCard
            title="出口抓拍摄像头"
            sub="CAM-OUT-01 · 车牌二次识别用于防换车逃费"
            extra={
              <button className="btn btn-sm" onClick={() => fileRef.current?.click()} disabled={busy}>
                <IconUpload size={14} />
                上传图片
              </button>
            }
          >
            <div className="camera">
              {image ? (
                <img src={image} alt="出口抓拍" />
              ) : (
                <div className="camera-empty">
                  <IconCamera size={30} />
                  <div style={{ marginTop: 8 }}>等待出场车辆 · 点击下方按钮模拟抓拍</div>
                </div>
              )}
              {busy && <div className="camera-scan" />}
              <div className="camera-overlay">
                <span className="camera-tag">CAM-OUT-01</span>
                {recognition && <span className="camera-tag">{recognition.engine}</span>}
              </div>
            </div>

            <input
              ref={fileRef}
              type="file"
              accept="image/*"
              hidden
              onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
            />

            <div className="row wrap" style={{ marginTop: 14 }}>
              <input
                className="input"
                style={{ maxWidth: 190 }}
                placeholder="车牌（留空取最近在场）"
                value={plateInput}
                onChange={(e) => setPlateInput(e.target.value.toUpperCase())}
              />
              <button className="btn btn-primary" onClick={scan} disabled={busy || phase === 'paid'}>
                <IconCamera size={15} />
                {busy ? '识别中…' : '模拟抓拍识别'}
              </button>
              {(phase === 'paid' || phase === 'left') && (
                <button className="btn btn-ghost" onClick={reset}>
                  下一辆车
                </button>
              )}
            </div>
          </SectionCard>

          <SectionCard title="出口道闸" sub="支付成功自动抬杆，车辆通过后地感回杆">
            <GateVisual gate={gate ?? live.gates.find((g) => g.code === 'GATE-OUT')} onPass={vehiclePassed} />
          </SectionCard>

          {recognition && session && (
            <div className="card" style={{ padding: 16 }}>
              <div className="spread">
                <div className="row">
                  <PlateTag plate={recognition.plate_no} color={recognition.plate_color} />
                  <span className="badge badge-blue">置信度 {(recognition.confidence ?? 0) * 100 > 0 ? ((recognition.confidence ?? 0) * 100).toFixed(1) : '—'}%</span>
                </div>
                <span className="small dim mono">车位 {session.spot_no}</span>
              </div>
              <div className="small dim" style={{ marginTop: 8 }}>
                入场时间 {fmtTime(session.entry_time)} · 停车 {fee?.duration_text ?? session.duration_text}
              </div>
            </div>
          )}
        </div>

        <div className="stack">
          {!fee && (
            <SectionCard title="账单" sub="识别成功后自动生成计费单">
              <div className="empty">
                等待出口识别…
                <div className="small dim" style={{ marginTop: 6 }}>
                  计费规则：1 元 / 小时，不足 1 小时按 1 小时计
                </div>
              </div>
            </SectionCard>
          )}

          {fee && phase !== 'paid' && phase !== 'left' && (
            <>
              <SectionCard title="停车费用" sub={`${fee.duration_text} · 计费 ${fee.billed_units} 小时`}>
                <div className="amount-hero">
                  <div className="label">应缴金额（元）</div>
                  <div className="value">
                    <small>¥</small>
                    {fee.amount_yuan.toFixed(2)}
                  </div>
                </div>
                <div className="fee-list">
                  {fee.breakdown.map((item) => (
                    <div className="fee-row" key={item.label}>
                      <span className="k">{item.label}</span>
                      <span className="v">{item.value}</span>
                    </div>
                  ))}
                </div>

                <div className="small dim" style={{ margin: '14px 0 8px' }}>
                  选择支付方式
                </div>
                <div className="channels">
                  {CHANNELS.map((item) => (
                    <button
                      key={item.code}
                      className={`channel${channel === item.code ? ' active' : ''}`}
                      onClick={() => switchChannel(item.code)}
                    >
                      <span className="channel-mark" style={{ background: item.color }}>
                        <item.icon size={15} />
                      </span>
                      <span>
                        <span className="channel-name">{item.label}</span>
                        <span className="small dim" style={{ display: 'block' }}>
                          扫码支付
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              </SectionCard>

              <SectionCard
                title="扫码支付"
                sub={order ? `订单号 ${order.order_no}` : '正在生成订单…'}
                extra={
                  order?.status === 'PENDING' ? (
                    <span className="badge badge-amber">
                      <IconMoney size={12} />
                      {countdownText}
                    </span>
                  ) : null
                }
              >
                <div className="qr-panel">
                  <div className={`qr-box${secondsLeft === 0 && order?.status === 'PENDING' ? ' expired' : ''}`}>
                    {order ? <QRCodeSVG value={order.qr_content || order.pay_url || order.order_no} size={126} level="M" /> : <span className="small dim">生成中…</span>}
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, marginBottom: 4 }}>
                      {channel === 'WECHAT' ? '微信扫一扫' : '支付宝扫一扫'} 支付 ¥{order?.amount_yuan.toFixed(2) ?? '0.00'}
                    </div>
                    <div className="small dim">
                      无人值守场景下，岗亭屏幕展示此二维码；本演示可点击下方按钮或打开手机支付页模拟扫码。
                    </div>
                    <div className="row" style={{ marginTop: 10 }}>
                      <a className="btn btn-sm" href={order ? `/pay/${order.order_no}` : '#'} target="_blank" rel="noreferrer">
                        打开手机支付页
                      </a>
                      <button className="btn btn-sm btn-primary" onClick={pay} disabled={!order || busy}>
                        <IconCheck size={14} />
                        模拟支付成功
                      </button>
                    </div>
                  </div>
                </div>
                <div className="small dim" style={{ marginTop: 10 }}>
                  回调地址：<span className="mono">POST /api/payments/notify</span>（HMAC 验签 + 幂等入账）
                </div>
              </SectionCard>
            </>
          )}

          {(phase === 'paid' || phase === 'left') && (
            <SectionCard title={phase === 'left' ? '离场完成' : '支付成功'} sub={phase === 'left' ? '地感已触发回杆，车位已释放' : '道闸抬杆中，请缓慢驶离'}>
              <div className="success-pop">
                <div className="success-ring">
                  <IconCheck size={34} />
                </div>
                <div style={{ marginTop: 12, fontWeight: 700, fontSize: 18 }}>
                  ¥{order ? order.amount_yuan.toFixed(2) : '0.00'}
                </div>
                <div className="small dim">{order?.channel_label ?? '免费放行'} · 交易成功</div>
              </div>
              <div className="fee-list">
                <div className="fee-row">
                  <span className="k">车牌号</span>
                  <span className="v">
                    <PlateTag plate={session?.plate_no} color={session?.plate_color} />
                  </span>
                </div>
                <div className="fee-row">
                  <span className="k">停车时长</span>
                  <span className="v">{fee?.duration_text}</span>
                </div>
                <div className="fee-row">
                  <span className="k">订单号</span>
                  <span className="v mono small">{order?.order_no ?? '—'}</span>
                </div>
                <div className="fee-row">
                  <span className="k">交易号</span>
                  <span className="v mono small">{order?.trade_no ?? '—'}</span>
                </div>
              </div>

              {phase === 'paid' && (
                <button className="btn btn-success btn-block btn-lg" style={{ marginTop: 14 }} onClick={vehiclePassed}>
                  {gateOpen ? '车辆已通过 · 出口回杆' : '车辆已通过 · 回收道闸'}
                </button>
              )}
              {phase === 'left' && (
                <button className="btn btn-primary btn-block btn-lg" style={{ marginTop: 14 }} onClick={reset}>
                  开始下一辆车
                </button>
              )}
            </SectionCard>
          )}
        </div>
      </div>
    </div>
  );
}
