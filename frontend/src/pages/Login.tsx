import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { ApiError } from '../api/client';
import {
  IconArrowRight,
  IconBarrier,
  IconCar,
  IconMoney,
  IconScan,
  IconShield,
  IconWechat,
} from '../components/Icons';

const HERO_FEATURES = [
  { icon: <IconScan size={20} />, label: '车牌识别' },
  { icon: <IconMoney size={20} />, label: '自动计费' },
  { icon: <IconWechat size={20} />, label: '扫码支付' },
  { icon: <IconBarrier size={20} />, label: '道闸抬杆' },
  { icon: <IconCar size={20} />, label: '车辆放行' },
  { icon: <IconShield size={20} />, label: '异常留痕' },
];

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
      <aside className="login-hero">
        <div className="login-hero-watermark" aria-hidden="true">
          <IconBarrier size={280} />
        </div>

        <div className="login-brand">
          <div className="brand-mark" style={{ background: 'rgba(255,255,255,.16)' }}>
            <IconBarrier size={20} />
          </div>
          <div>
            <div className="login-brand-name">智慧停车</div>
            <div className="login-brand-sub">UNATTENDED PARKING</div>
          </div>
        </div>

        <div className="login-hero-visual">
          <div className="login-features">
            {HERO_FEATURES.map((item) => (
              <div className="login-feature" key={item.label}>
                <div className="login-feature-icon">{item.icon}</div>
                <div className="login-feature-label">{item.label}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="login-copyright">Smart Parking Platform · v1.0.0</div>
      </aside>

      <main className="login-form-wrap">
        <form className="login-card" onSubmit={submit}>
          <div className="login-card-head">
            <div className="login-card-brand">
              <div className="brand-mark">
                <IconBarrier size={18} />
              </div>
              <div>
                <div className="login-brand-name" style={{ color: 'var(--text)' }}>智慧停车</div>
                <div className="login-brand-sub" style={{ color: 'var(--muted)' }}>UNATTENDED PARKING</div>
              </div>
            </div>
            <span className="login-eyebrow">ADMIN CONSOLE</span>
            <h3>运营后台登录</h3>
            <div className="login-sub">使用车场管理员账号进入控制台</div>
          </div>

          <div className="login-fields">
            <div className="field">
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
            <div className="field">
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
          </div>

          {error && <div className="login-error">{error}</div>}

          <button className="btn btn-primary login-submit" type="submit" disabled={loading}>
            {loading ? (
              <span className="spin">◌</span>
            ) : (
              <>
                进入控制台
                <IconArrowRight size={16} />
              </>
            )}
          </button>

          <div className="login-hint">
            演示账号 <span className="mono">admin</span> / <span className="mono">Admin@12345</span>
            ，可在后端 <span className="mono">.env</span> 中修改；登录令牌仅存于 httpOnly Cookie。
          </div>
        </form>
      </main>
    </div>
  );
}