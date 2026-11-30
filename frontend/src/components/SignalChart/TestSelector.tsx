import { DownOutlined } from '@ant-design/icons';
import { Dropdown } from 'antd';

type TestOption = { id: string; name: string; anomalous?: boolean };

export default function TestSelector({ tests, value, onChange }: {
  tests: TestOption[];
  value: string;
  onChange: (id: string) => void;
}) {
  const selected = tests.find((test) => test.id === value);
  const label = (test?: TestOption) => <span className={`signal-test-name${test?.anomalous ? ' is-anomalous' : ''}`}>{test?.name}</span>;
  if (tests.length < 2) return label(selected);
  return <Dropdown trigger={['click']} getPopupContainer={(trigger) => trigger.parentElement!}
    menu={{ selectedKeys: [value], items: tests.map((test) => ({ key: test.id, label: label(test) })),
      onClick: ({ key }) => { if (key !== value) onChange(key); } }}>
    <button type="button" className="signal-test-selector" aria-label="Change test">
      {label(selected)}<DownOutlined aria-hidden="true" />
    </button>
  </Dropdown>;
}
