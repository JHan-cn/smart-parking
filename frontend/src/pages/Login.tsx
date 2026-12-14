import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { ApiError } from '../api/client';
import { IconBarrier, IconShield } from '../components/Icons';

export function Login() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('Admin@12345');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError('');
    setLoading(true);
    try {
      await login(username.trim(), password);
      navigate('/', { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请稍后重试');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-hero">
        <div>
          <div className="row" style={{ gap: 10, marginBottom: 42 }}>
            <div className="brand-mark" style={{ background: 'rgba(255,255,255,.16)' }}>
              <IconBarrier size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: 15 }}>智慧停车</div>
              <div style={{ fontSize: 11, opacity: 0.6, letterSpacing: '0.08em' }}>UNATTENDED PARKING</div>
            </div>
          </div>
          <h2>
            无人值守停车收费
            <br />
            从识别到抬杆只要 3 秒
          </h2>
          <p>
            摄像头抓拍 → 车牌识别 → 自动计费 → 微信/支付宝扫码 → 道闸抬杆 → 车辆驶离回杆，
            全流程无人工干预，异常情况自动留痕可追溯。
          </p>
          <div className="hero-points">
            {[
              'OpenCV + ONNX 车牌识别，支持蓝牌/绿牌/黄牌',
              '1 元/小时自动计费，规则可配置、可审计',
              '支付回调幂等入账，抬杆与地感回杆状态机',
            ].map((text) => (
              <div className="hero-point" key={text}>
                <span className="tick">
                  <IconShield size={11} />
                </span>
                {text}
              </div>
            ))}
          </div>
        </div>
        <div style={{ fontSize: 12, opacity: 0.5 }}>Smart Parking Platform · v1.0.0</div>
      </div>

      <div className="login-form-wrap">
        <form className="login-card" onSubmit={submit}>
          <h3>运营后台登录</h3>
          <div className="small dim" style={{ marginBottom: 22 }}>
            使用车场管理员账号进入控制台
          </div>

          <div className="field" style={{ marginBottom: 14 }}>
            <label htmlFor="username">账号</label>
            <input
              id="username"
              className="input"
              value={username}
              autoComplete="username"
              onChange={(e) => setUsername(e.target.value)}
              placeholder="请输入账号"
            />
          </div>
          <div className="field" style={{ marginBottom: 18 }}>
            <label htmlFor="password">密码</label>
            <input
              id="password"
              className="input"
              type="password"
              value={password}
              autoComplete="current-password"
              onChange={(e) => setPassword(e.target.value)}
              placeholder="请输入密码"
            />
          </div>

          {error && (
            <div className="badge badge-red" style={{ width: '100%', justifyContent: 'center', marginBottom: 14, padding: '8px' }}>
              {error}
            </div>
          )}

          <button className="btn btn-primary btn-lg btn-block" type="submit" disabled={loading}>
            {loading ? <span className="spin">◌</span> : '进入控制台'}
          </button>

          <div className="login-hint">
            演示账号：<span className="mono">admin</span> / <span className="mono">Admin@12345</span>
            <br />
            账号信息可在后端 <span className="mono">.env</span> 中修改，令牌仅存于 httpOnly Cookie。
          </div>
        </form>
      </div>
    </div>
  );
}
