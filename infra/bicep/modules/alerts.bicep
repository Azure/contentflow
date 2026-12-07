// Operational alerts for ContentFlow (failed, abandoned and recovered executions, API errors,
// authentication failure spikes). Queries use the audit events written by the API.

@description('Location for the alert rules')
param location string = resourceGroup().location

@description('Log Analytics workspace resource ID that receives Application Insights telemetry')
param logAnalyticsWorkspaceId string

@description('Name prefix for alert resources')
param namePrefix string

@description('Email address notified by the action group. Empty creates the rules without notifications.')
param alertEmail string = ''

@description('Tags for resources')
param tags object = {}

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (!empty(alertEmail)) {
  name: '${namePrefix}-ops'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'cfops'
    enabled: true
    emailReceivers: [
      {
        name: 'operations'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

var rules = [
  {
    name: 'execution-failures'
    description: 'ContentFlow executions failed or were abandoned after their maximum attempts.'
    severity: 2
    threshold: 0
    query: 'AppTraces | where tostring(Properties.audit_action) in ("execution.failed", "execution.abandoned") | summarize Count = count()'
  }
  {
    name: 'execution-recoveries'
    description: 'Executions were recovered from an expired lease (replica terminated during work).'
    severity: 3
    threshold: 0
    query: 'AppTraces | where tostring(Properties.audit_action) == "execution.recovered" | summarize Count = count()'
  }
  {
    name: 'api-server-errors'
    description: 'The ContentFlow API returned server errors.'
    severity: 2
    threshold: 5
    query: 'AppRequests | where ResultCode startswith "5" | summarize Count = count()'
  }
  {
    name: 'authentication-failures'
    description: 'Spike in rejected tokens or authorization denials.'
    severity: 2
    threshold: 50
    query: 'AppTraces | where tostring(Properties.audit_action) in ("authentication.failed", "authorization.denied") | summarize Count = count()'
  }
]

resource alertRules 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [
  for rule in rules: {
    name: '${namePrefix}-${rule.name}'
    location: location
    tags: tags
    properties: {
      displayName: '${namePrefix} ${rule.name}'
      description: rule.description
      severity: rule.severity
      enabled: true
      scopes: [logAnalyticsWorkspaceId]
      evaluationFrequency: 'PT15M'
      windowSize: 'PT15M'
      criteria: {
        allOf: [
          {
            query: rule.query
            timeAggregation: 'Total'
            metricMeasureColumn: 'Count'
            operator: 'GreaterThan'
            threshold: rule.threshold
            failingPeriods: {
              numberOfEvaluationPeriods: 1
              minFailingPeriodsToAlert: 1
            }
          }
        ]
      }
      autoMitigate: true
      actions: {
        actionGroups: empty(alertEmail) ? [] : [actionGroup.id]
      }
    }
  }
]
