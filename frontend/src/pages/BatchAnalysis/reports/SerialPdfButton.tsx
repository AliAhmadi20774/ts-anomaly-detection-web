import { FilePdfOutlined } from '@ant-design/icons';
import { App, Button } from 'antd';
import { useState } from 'react';
import { batchAnalyses } from '@/services/batchAnalyses';
import { downloadFile } from '@/utils/testReport';

export default function SerialPdfButton({ jobId, deviceId, serialNumber }: {
  jobId: string; deviceId: string; serialNumber: string;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const download = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const pdf = await batchAnalyses.pdf(jobId, deviceId);
      downloadFile(pdf, `${serialNumber}-anomaly-report.pdf`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Could not download the PDF report.');
    } finally {
      setBusy(false);
    }
  };
  return <Button size="small" icon={<FilePdfOutlined />} loading={busy} onClick={download}
    aria-label={`Download PDF for ${serialNumber}`}>PDF</Button>;
}
