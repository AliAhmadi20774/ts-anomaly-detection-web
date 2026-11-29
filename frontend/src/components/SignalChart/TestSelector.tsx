import { DownOutlined } from '@ant-design/icons';
import { Dropdown } from 'antd';

export default function TestSelector({ tests, value, onChange }: {
  tests: { id: string; name: string }[];
  value: string;
  onChange: (id: string) => void;
}) {
  const name = tests.find((test) => test.id === value)?.name;
  if (tests.length < 2) return <span className="signal-test-name">{name}</span>;
  return <Dropdown trigger={['click']} getPopupContainer={(trigger) => trigger.parentElement!}
    menu={{ selectedKeys: [value], items: tests.map((test) => ({ key: test.id, label: test.name })),
      onClick: ({ key }) => { if (key !== value) onChange(key); } }}>
    <button type="button" className="signal-test-selector" aria-label="Change test">
      <span className="signal-test-name">{name}</span><DownOutlined aria-hidden="true" />
    </button>
  </Dropdown>;
}
