import { useRef, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { VisionResult } from '../api/types';
import { useToast } from '../hooks/useToast';
import { PlateTag, SectionCard } from '../components/Ui';
import { IconCamera, IconUpload } from '../components/Icons';

export function Vision() {
  const { push } = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [result, setResult] = useState<VisionResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [plate, setPlate] = useState('');

  const analyzeFile = async (file: File) => {
    setBusy(true);
    try {
      setResult(await api.visionAnalyze(file));
    } catch (err) {
      push(err instanceof ApiError ? err.message : '识别失败', 'error');
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const capture = async () => {
    setBusy(true);
    try {
      const shot = await api.simCapture({ plate_no: plate.trim() || undefined });
      const analyzed = await fetch(shot.images.annotated || '').then(async (res) => {
        if (!res.ok) return null;
        const blob = await res.blob();
        return new File([blob], 'capture.jpg', { type: 'image/jpeg' });
      });
      if (analyzed) {
        setResult(await api.visionAnalyze(analyzed));
      } else {
        push('合成抓拍失败，请检查后端服务', 'error');
      }
    } catch (err) {
      push(err instanceof ApiError ? err.message : '生成失败', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-head">
        <div>
          <h2 className="page-title">图像处理实验台</h2>
          <div className="page-desc">上传任意车牌图片，查看灰度化、边缘检测、形态学、轮廓筛选到识别的完整链路</div>
        </div>
        <div className="row wrap">
          <input
            className="input"
            style={{ maxWidth: 170 }}
            placeholder="合成车牌（可留空）"
            value={plate}
            onChange={(e) => setPlate(e.target.value.toUpperCase())}
          />
          <button className="btn" onClick={capture} disabled={busy}>
            <IconCamera size={15} />
            合成抓拍并分析
          </button>
          <button className="btn btn-primary" onClick={() => fileRef.current?.click()} disabled={busy}>
            <IconUpload size={15} />
            {busy ? '处理中…' : '上传图片分析'}
          </button>
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        hidden
        onChange={(e) => e.target.files?.[0] && analyzeFile(e.target.files[0])}
      />

      <div className="stack">
        <SectionCard
          title="识别结论"
          sub={result ? `识别引擎 ${result.engine} · 输出 ${result.candidates.length} 个候选` : '尚无分析结果'}
        >
          {result ? (
            <div className="row wrap" style={{ gap: 18 }}>
              <div>
                <div className="small dim">车牌号</div>
                <div style={{ marginTop: 4 }}>
                  <PlateTag plate={result.plate_no} color={result.plate_color} />
                </div>
              </div>
              <div>
                <div className="small dim">置信度</div>
                <div style={{ fontWeight: 700, fontSize: 18 }}>{(result.confidence * 100).toFixed(1)}%</div>
              </div>
              <div>
                <div className="small dim">包围框 (x1,y1,x2,y2)</div>
                <div className="mono small">{result.bbox.join(', ')}</div>
              </div>
              <div>
                <div className="small dim">底色</div>
                <div className="small">
                  {result.plate_color === 'GREEN' ? '新能源绿牌' : result.plate_color === 'YELLOW' ? '大型车黄牌' : '小型车蓝牌'}
                </div>
              </div>
              {result.candidates.length > 1 && (
                <div>
                  <div className="small dim">其它候选</div>
                  <div className="row" style={{ gap: 6 }}>
                    {result.candidates.slice(1, 4).map((item) => (
                      <span key={item.plate_no} className="badge badge-gray mono">
                        {item.plate_no} {(item.confidence * 100).toFixed(0)}%
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="empty">上传一张图片或点击「合成抓拍并分析」开始</div>
          )}
        </SectionCard>

        {result && (
          <SectionCard title="处理链路" sub="每一步中间结果均落盘，可逐张对照" bodyClass="tight">
            <div className="vision-grid">
              {result.steps.map((step) => (
                <div className="vision-item" key={step.key}>
                  {step.url ? (
                    <img src={step.url} alt={step.title} />
                  ) : (
                    <div className="empty" style={{ aspectRatio: '16 / 10', paddingTop: 48 }}>
                      无图像
                    </div>
                  )}
                  <div className="vision-cap">
                    <b>{step.title}</b>
                    <span>{step.desc}</span>
                  </div>
                </div>
              ))}
            </div>
          </SectionCard>
        )}
      </div>
    </div>
  );
}
