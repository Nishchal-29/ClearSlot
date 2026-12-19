import { ArrowLeftRight, ArrowRight } from 'lucide-react';
import { planningAssistantName } from './PlanningQuestions';

const flows = [
  {
    title: 'Scheduled forecasts',
    steps: [
      ['Amazon EventBridge Scheduler', 'Starts ingestion and forecasting on separate schedules.'],
      ['AWS Lambda workers', 'Ingestion pulls OpenAQ readings. The forecast worker reads them and runs the PM2.5 model.'],
      ['Amazon DynamoDB', 'Stores the readings and hourly station forecasts.'],
    ],
    readWriteAt: 2,
  },
  {
    title: 'Requests from the dashboard',
    steps: [
      ['AWS Amplify Hosting', 'Hosts the ClearSlot web app.'],
      ['Amazon API Gateway', 'Routes requests from the dashboard.'],
      ['AWS Lambda API', 'Handles forecast, recommendation, and Guide requests.'],
    ],
  },
  {
    title: 'Recommendations',
    steps: [
      ['Amazon DynamoDB', 'Supplies nearby station readings and forecasts.'],
      ['AWS Lambda API', 'Estimates venue PM2.5 and ranks activity windows. Uses Open-Meteo for regional fallback.'],
      ['Amazon DynamoDB', 'Saves the results as a recommendation snapshot.'],
    ],
  },
  {
    title: planningAssistantName,
    steps: [
      ['Amazon DynamoDB', 'Supplies the saved recommendation snapshot.'],
      ['AWS Lambda API', 'Answers from the verified snapshot or recalculates a changed plan.'],
      ['Amazon Bedrock', 'Amazon Nova Lite identifies what the user is asking.'],
    ],
    readWriteAt: 2,
  },
];

export function AwsArchitecture() {
  return <section className="about-block" aria-labelledby="aws-architecture-heading">
    <h2 id="aws-architecture-heading">AWS architecture</h2>
    <div className="aws-architecture">
      {flows.map(({ title, steps, readWriteAt }) => <div className="aws-flow" key={title}>
        <h3>{title}</h3>
        <ol className="aws-flow-steps">
          {steps.map(([name, purpose], index) => {
            const Connector = index === readWriteAt ? ArrowLeftRight : ArrowRight;
            return <li key={purpose}>
              {index > 0 && <Connector className="aws-flow-arrow" size={17} aria-hidden="true"/>}
              <div className="aws-flow-node"><strong>{name}</strong><p>{purpose}</p></div>
            </li>;
          })}
        </ol>
      </div>)}
    </div>
  </section>;
}
