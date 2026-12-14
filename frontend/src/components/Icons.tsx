import type { ReactNode } from 'react';

interface IconProps {
  size?: number;
}

const wrap = (children: ReactNode, size = 18) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    {children}
  </svg>
);

export const IconDashboard = ({ size }: IconProps) =>
  wrap(
    <>
      <rect x="3" y="3" width="7" height="9" rx="1.5" />
      <rect x="14" y="3" width="7" height="5" rx="1.5" />
      <rect x="14" y="11" width="7" height="10" rx="1.5" />
      <rect x="3" y="15" width="7" height="6" rx="1.5" />
    </>,
    size,
  );

export const IconEntry = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M14 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
      <path d="M10 8l4 4-4 4" />
      <path d="M3 12h11" />
    </>,
    size,
  );

export const IconExit = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M10 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h4" />
      <path d="M16 8l4 4-4 4" />
      <path d="M9 12h11" />
    </>,
    size,
  );

export const IconList = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M8 6h13M8 12h13M8 18h13" />
      <circle cx="3.5" cy="6" r="1" />
      <circle cx="3.5" cy="12" r="1" />
      <circle cx="3.5" cy="18" r="1" />
    </>,
    size,
  );

export const IconReceipt = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2V3z" />
      <path d="M9 8h6M9 12h6" />
    </>,
    size,
  );

export const IconScan = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M3 8V5a2 2 0 0 1 2-2h3M16 3h3a2 2 0 0 1 2 2v3M21 16v3a2 2 0 0 1-2 2h-3M8 21H5a2 2 0 0 1-2-2v-3" />
      <path d="M7 12h10" />
    </>,
    size,
  );

export const IconLogout = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M15 18l-6-6 6-6" />
      <path d="M9 12h12" />
      <path d="M5 4v16" />
    </>,
    size,
  );

export const IconCheck = ({ size }: IconProps) => wrap(<path d="M20 6L9 17l-5-5" />, size);
export const IconClose = ({ size }: IconProps) => wrap(<path d="M18 6L6 18M6 6l12 12" />, size);

export const IconCar = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M5 17h14M4 17v-4l2-5h12l2 5v4" />
      <circle cx="7.5" cy="17.5" r="1.6" />
      <circle cx="16.5" cy="17.5" r="1.6" />
    </>,
    size,
  );

export const IconClock = ({ size }: IconProps) =>
  wrap(
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3.5 2" />
    </>,
    size,
  );

export const IconMoney = ({ size }: IconProps) =>
  wrap(
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9 8h3.2a2.3 2.3 0 0 1 0 4.6H9m0 0h6M9 8v9" />
    </>,
    size,
  );

export const IconRefresh = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M20 11a8 8 0 1 0-2.3 5.6" />
      <path d="M20 4v7h-7" />
    </>,
    size,
  );

export const IconSearch = ({ size }: IconProps) =>
  wrap(
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="M16.5 16.5L21 21" />
    </>,
    size,
  );

export const IconCamera = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M4 8h3l1.5-2h7L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
      <circle cx="12" cy="13" r="3.2" />
    </>,
    size,
  );

export const IconUpload = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M12 16V4" />
      <path d="M7 9l5-5 5 5" />
      <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
    </>,
    size,
  );

export const IconBolt = ({ size }: IconProps) => wrap(<path d="M13 2L4 14h6l-1 8 9-12h-6l1-8z" />, size);

export const IconArrowRight = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M5 12h14" />
      <path d="M13 6l6 6-6 6" />
    </>,
    size,
  );

export const IconSettings = ({ size }: IconProps) =>
  wrap(
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.9 1.2 2 2 0 1 1-4 0 1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3 15a2 2 0 1 1 0-4 1.7 1.7 0 0 0 1.5-2.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.7 1.7 0 0 0 10 4a2 2 0 1 1 4 0 1.7 1.7 0 0 0 2.8 1.5l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1A1.7 1.7 0 0 0 21 11a2 2 0 1 1 0 4z" />
    </>,
    size,
  );

export const IconWechat = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M9.5 4C5.9 4 3 6.4 3 9.4c0 1.7 1 3.3 2.6 4.3L5 16l2.6-1.3c.6.2 1.2.3 1.9.3" />
      <path d="M21 14.5c0-2.5-2.4-4.5-5.4-4.5s-5.4 2-5.4 4.5S12.6 19 15.6 19c.6 0 1.2-.1 1.7-.3L20 20l-.6-2c1-.8 1.6-2.1 1.6-3.5z" />
    </>,
    size,
  );

export const IconAlipay = ({ size }: IconProps) =>
  wrap(
    <>
      <rect x="3" y="3" width="18" height="18" rx="4" />
      <path d="M7 9h10M12 6v6M7.5 15.5c2.5 1.8 5.5 1.5 9-1.5" />
    </>,
    size,
  );

export const IconShield = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M12 3l7 3v6c0 4.4-3 7.4-7 9-4-1.6-7-4.6-7-9V6l7-3z" />
      <path d="M9 12l2 2 4-4" />
    </>,
    size,
  );

export const IconBarrier = ({ size }: IconProps) =>
  wrap(
    <>
      <path d="M4 21V9" />
      <path d="M4 9h12" />
      <path d="M16 9v3" />
      <path d="M20 21h-6" />
      <circle cx="4" cy="21" r="0.6" />
    </>,
    size,
  );
