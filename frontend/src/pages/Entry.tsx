import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { Gate, Recognition, Session } from '../api/types';
import { useLiveContext } from '../hooks/LiveContext';
import { useToast } from '../hooks/useToast';
import { GateVisual } from '../components/GateVisual';
import { PlateTag, SectionCard } from '../components/Ui';
import { IconCamera, IconCheck, IconUpload } from '../components/Icons';
import { fmtFull, fmtTime } from '../utils/format';

const PLATE_HINT = ['粤B12345', '京A88888', '沪C66T88', '浙B9Q7L2'];

export function Entry() {
  const { push } = useToast();
  const live = useLiveContext();
  const fileRef = useRef<HTMLInputElement>(null);
  const [plateInput, setPlateInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [image, setImage] = useState<string | null>(null);
  const [recognition, setRecognition] = useState<Recognition | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [gate, setGate] = useState<Gate | null>(null);

  useEffect(() => {
    const gateIn = live.gates.find((g) => g.code === 'GATE-IN');
    if (gateIn) setGate((prev) => (prev?.state === gateIn.state ? prev : gateIn));
  }, [live.gates]);

  const simulate = async () => {
    setBusy(true);
    try {
      const res = await api.simEntry({ plate_no: plateInput.trim() || undefined, park_minutes: 0 });
      setImage(res.images.annotated || res.images.raw || null);
      setRecognition(res.recognition);
      setSession(res.session);
      setGate(res.gate);
      push(`${res.recognition.plate_no} 识别成功，已分配车位 ${res.session.spot_no}`, 'success');
    } catch (err) {
      push(err instanceof ApiError ? err.message : '识别失败', 'error');
    } finally {
      setBusy(false);
    }
  };

  const upload = async (file: File) => {
    setBusy(true);
    try {
      const res = await api.entryRecognize(file);
      setImage(res.recognition.images?.annotated || null);
      setRecognition(res.recognition);
      setSession(res.session);
      setGate(res.gate);
      push(`${res.recognition.plate_no} 识别成功`, 'success');
    } catch (err) {
      push(err instanceof ApiError ? err.message : '识别失败', 'error');
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const vehiclePassed = async () => {
    try {
      const res = await api.gatePassed('GATE-IN');
      setGate(res.gate);
      push('地感已触发，入口回杆完成', 'success');
    } catch (err) {
      push(err instanceof ApiError ? err.message : '操作失败', 'error');
    }
  };

  const reset = () => {
    setImage(null);
    setRecognition(null);
    setSession(null);
    setPlateInput('');
  };

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">入口无人值守终端</h2>
          <div className="page-desc">摄像头抓拍 → 车牌识别 → 建立停车记录 → 入口抬杆放行</div>
        </div>
        <div className="steps">
          <span className={`step${session ? ' done' : ' active'}`}>
            <span className="step-num">{session ? '✓' : 1}</span>
            抓拍识别
          </span>
          <span className="step-line" />
          <span className={`step${session ? ' done' : ''}`}>
            <span className="step-num">{session ? '✓' : 2}</span>
            建立记录
          </span>
          <span className="step-line" />
          <span className={`step${gate && (gate.state === 'OPEN' || gate.state === 'OPENING') ? ' active' : ''}`}>
            <span className="step-num">3</span>
            抬杆放行
          </span>
        </div>
      </div>

      <div className="grid-2">
        <div className="stack">
          <SectionCard
            title="入口抓拍摄像头"
            sub="CAM-IN-01 · 1280×720 · 模拟枪机"
            extra={
              <button className="btn btn-sm" onClick={() => fileRef.current?.click()} disabled={busy}>
                <IconUpload size={14} />
                上传图片
              </button>
            }
          >
            <div className="camera">
              {image ? (
                <img src={image} alt="入口抓拍" />
              ) : (
                <div className="camera-empty">
                  <IconCamera size={30} />
                  <div style={{ marginTop: 8 }}>等待车辆驶入 · 点击下方按钮模拟抓拍</div>
                </div>
              )}
              {busy && <div className="camera-scan" />}
              <div className="camera-overlay">
                <span className="camera-tag">CAM-IN-01</span>
                {recognition && <span className="camera-tag">PLATE {recognition.engine}</span>}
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
                placeholder="指定车牌（可留空随机）"
                value={plateInput}
                onChange={(e) => setPlateInput(e.target.value.toUpperCase())}
              />
              <button className="btn btn-primary" onClick={simulate} disabled={busy}>
                <IconCamera size={15} />
                {busy ? '识别中…' : '模拟抓拍识别'}
              </button>
              {session && (
                <button className="btn btn-ghost" onClick={reset}>
                  下一辆车
                </button>
              )}
            </div>
            <div className="row wrap small dim" style={{ marginTop: 8 }}>
              快捷车牌：
              {PLATE_HINT.map((plate) => (
                <button key={plate} className="badge badge-gray" style={{ border: 'none' }} onClick={() => setPlateInput(plate)}>
                  {plate}
                </button>
              ))}
            </div>
          </SectionCard>

          <SectionCard title="入口道闸" sub="识别通过后自动抬杆，车辆通过地感后回杆">
            <GateVisual gate={gate ?? live.gates.find((g) => g.code === 'GATE-IN')} onPass={vehiclePassed} />
          </SectionCard>
        </div>

        <div className="stack">
          <SectionCard title="识别结果" sub="深度学习 ONNX 检测 + 字符识别">
            {recognition ? (
              <>
                <div className="spread">
                  <PlateTag plate={recognition.plate_no} color={recognition.plate_color} />
                  <span className="badge badge-green">
                    <IconCheck size={12} />
                    置信度 {recognition.confidence ? (recognition.confidence * 100).toFixed(1) : '—'}%
                  </span>
                </div>
                <div className="fee-list" style={{ marginTop: 12 }}>
                  <div className="fee-row">
                    <span className="k">识别引擎</span>
                    <span className="v mono">{recognition.engine}</span>
                  </div>
                  <div className="fee-row">
                    <span className="k">车牌底色</span>
                    <span className="v">{recognition.plate_color === 'GREEN' ? '新能源绿牌' : '小型汽车蓝牌'}</span>
                  </div>
                  <div className="fee-row">
                    <span className="k">识别时间</span>
                    <span className="v mono">{fmtTime(new Date().toISOString())}</span>
                  </div>
                </div>
              </>
            ) : (
              <div className="empty">尚未识别到车辆</div>
            )}
          </SectionCard>

          <SectionCard title="入场记录" sub="记录建档成功后入口自动抬杆">
            {session ? (
              <>
                <div className="spread">
                  <div>
                    <div className="small dim">车牌号</div>
                    <div style={{ marginTop: 4 }}>
                      <PlateTag plate={session.plate_no} color={session.plate_color} />
                    </div>
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <div className="small dim">分配车位</div>
                    <div style={{ fontWeight: 700, fontSize: 18 }}>{session.spot_no}</div>
                  </div>
                </div>
                <div className="fee-list" style={{ marginTop: 12 }}>
                  <div className="fee-row">
                    <span className="k">入场时间</span>
                    <span className="v mono">{fmtFull(session.entry_time)}</span>
                  </div>
                  <div className="fee-row">
                    <span className="k">计费标准</span>
                    <span className="v">¥1.00 / 小时（不足 1 小时按 1 小时）</span>
                  </div>
                  <div className="fee-row">
                    <span className="k">入场来源</span>
                    <span className="v">{session.entry_source === 'SIMULATOR' ? '模拟终端' : '终端摄像头'}</span>
                  </div>
                  <div className="fee-row">
                    <span className="k">当前状态</span>
                    <span className="v">
                      <span className="badge badge-blue">在场</span>
                    </span>
                  </div>
                </div>
                <button className="btn btn-success btn-block btn-lg" style={{ marginTop: 14 }} onClick={vehiclePassed}>
                  <IconCheck size={16} />
                  车辆已通过 · 入口回杆
                </button>
              </>
            ) : (
              <div className="empty">识别成功后自动生成入场记录</div>
            )}
          </SectionCard>

          {session && (
            <div className="card" style={{ padding: 16 }}>
              <div className="row" style={{ gap: 8 }}>
                <span className="badge badge-green">入场完成</span>
                <span className="small dim">请在出口终端出示同一车牌进行出场计费</span>
              </div>
              <div className="small dim" style={{ marginTop: 8 }}>
                出场时按实际停车时长结算，标准为 1 元/小时
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
