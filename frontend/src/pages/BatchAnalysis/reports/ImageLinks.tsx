import { CheckOutlined } from '@ant-design/icons';
import { useState } from 'react';
import { batchAnalyses, type ReportSerial } from '@/services/batchAnalyses';

export default function ImageLinks({ jobId, images, opened, markOpened }: {
  jobId: string; images: ReportSerial['images']; opened: Set<string>; markOpened: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const labels = new Map<string, number>();
  for (const image of images) {
    const label = `${image.test_name} / ${image.section_name}`;
    labels.set(label, (labels.get(label) ?? 0) + 1);
  }
  const link = (image: ReportSerial['images'][number]) => {
    const fullLabel = `${image.test_name} / ${image.section_name} / ${image.config_name}`;
    const shortLabel = `${image.test_name} / ${image.section_name}`;
    const viewed = opened.has(image.analysis_id);
    return <a key={image.analysis_id} href={batchAnalyses.imageUrl(jobId, image.analysis_id)}
      target="_blank" rel="noopener noreferrer" aria-label={fullLabel}
      className={`batch-report-image-link${viewed ? ' is-opened' : ''}`}
      title={`${fullLabel} - ${viewed ? 'Opened' : 'Not opened'}`}
      onClick={() => markOpened(image.analysis_id)}
      onAuxClick={(event) => { if (event.button === 1) markOpened(image.analysis_id); }}>
      <span>{labels.get(shortLabel)! > 1 ? fullLabel : shortLabel}</span>
      {viewed && <CheckOutlined aria-hidden="true" />}
    </a>;
  };
  return <div className="batch-report-images">
    {images.slice(0, 3).map(link)}
    {images.length > 3 && <>
      <button type="button" className="batch-report-images-toggle" aria-expanded={expanded}
        aria-label={expanded ? 'Show fewer images' : `Show ${images.length - 3} more images`}
        onClick={() => setExpanded(!expanded)}>{expanded ? 'Less' : `+${images.length - 3}`}</button>
      {expanded && <div className="batch-report-images-more" role="region" aria-label="More anomaly images" tabIndex={0}>
        {images.slice(3).map(link)}
      </div>}
    </>}
  </div>;
}
