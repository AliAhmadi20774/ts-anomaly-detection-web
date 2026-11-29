import { ExperimentOutlined } from '@ant-design/icons';
import { history, useModel } from '@umijs/max';
import { Button } from 'antd';
import { hasPermission } from '@/services/auth';

export default function BatchAnalysis({ batchId }: { batchId: string }) {
  const { initialState } = useModel('@@initialState');
  if (!hasPermission(initialState?.currentUser, 'algorithms.view_batchanalysisrun')) return null;
  return <Button icon={<ExperimentOutlined aria-hidden="true" />} onClick={() => history.push(`/serial-batches/${batchId}/analysis`)}>
    Anomaly detection
  </Button>;
}
