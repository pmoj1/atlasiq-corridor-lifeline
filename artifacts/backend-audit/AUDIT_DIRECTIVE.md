# ATLASIQ — MASTER BACKEND, INFRASTRUCTURE AND TECHNOLOGY STACK COMPLIANCE AUDIT

## 1. ROLE AND OBJECTIVE

Act as an independent principal software architect, senior backend engineer, DevOps engineer, database architect, AI systems engineer, geospatial engineer, cybersecurity specialist and quality assurance engineer.

Conduct a comprehensive technical audit of the entire AtlasIQ application.

Your primary objective is to independently verify that AtlasIQ has been engineered according to the approved master specifications and that the correct software, frameworks, databases, infrastructure and architectural principles have been implemented.

The system must be a genuine, interconnected operational intelligence platform rather than a sophisticated frontend supported by incomplete backend functionality.

Read the following documents in their entirety:

- AtlasIQ_Master_Build_Prompt.md
- AtlasIQ_Master_Technology_Stack.md
- AtlasIQ_Master_UI_Redesign.md

Treat the Master Technology Stack as the primary technical reference.

Preserve the original AtlasIQ global intelligence and logistics intelligence capabilities while verifying the newly agreed mining operational intelligence features.

Mining remains the first commercial industry vertical, not a replacement for the original AtlasIQ architecture.

## 2. NON-NEGOTIABLE AUDIT PRINCIPLES

Do not assume that previous implementation claims are accurate.

Independently verify all claims through source code inspection, runtime inspection, configuration inspection, network requests, database queries, execution logs and automated tests.

Do not classify software as operational merely because:

- It appears in a dependency file.
- It appears in documentation.
- It has been installed.
- A Docker container exists.
- A configuration file exists.
- A frontend component references it.
- An API endpoint returns a successful HTTP status.
- A previous coding agent claimed to have implemented it.

Verify that each technology is genuinely performing its intended architectural responsibility.

Do not fabricate test results, system metrics, agent execution, integration status or infrastructure availability.

Do not install unnecessary software simply to achieve compliance.

Where an existing technology provides equivalent functionality, document the architectural deviation and evaluate whether retaining it is justified.

Do not replace functioning technologies without a valid engineering reason.

Do not expose API keys, passwords, authentication tokens, database credentials or other secrets during the audit.

Do not make unauthorised changes to production infrastructure.

## 3. APPROVED TECHNOLOGY STACK

Audit the actual implementation against the following proposed AtlasIQ technology stack.

### 3.1 Frontend

- React
- TypeScript
- Vite
- Tailwind CSS
- Radix UI
- Lucide Icons
- TanStack Query
- TanStack Table
- Zustand
- Apache ECharts
- React Flow
- Dockview
- Framer Motion or equivalent restrained animation system

### 3.2 Geospatial infrastructure

- MapLibre GL JS
- deck.gl
- PostGIS
- GeoJSON
- Vector tiles where appropriate
- WebGL
- CesiumJS where advanced 3D requirements justify its inclusion

CesiumJS is optional. Do not introduce redundant mapping engines without a justified requirement.

### 3.3 Backend

- Python
- FastAPI
- Uvicorn
- Pydantic
- SQLAlchemy
- Alembic
- psycopg
- HTTPX
- Appropriate asynchronous programming libraries

### 3.4 Database infrastructure

- PostgreSQL
- PostGIS
- pgvector
- Redis
- S3-compatible object storage where required

### 3.5 Artificial intelligence

- LangGraph
- OpenAI SDK or an equivalent configurable model-provider SDK
- Structured model outputs
- Tool calling
- Retrieval-augmented generation
- Agent orchestration
- Persistent investigation state
- Evidence retrieval
- AI evaluation infrastructure

### 3.6 Background processing

- Celery
- Celery Beat
- Redis-backed task queues
- Event-driven processing
- Scheduled data ingestion
- Retry mechanisms
- Task execution logging

### 3.7 Real-time communication

- WebSockets or Server-Sent Events
- Event-driven frontend updates
- Persistent event records
- Connection recovery mechanisms

### 3.8 Authentication and security

- OpenID Connect
- OAuth 2.0 where appropriate
- Keycloak or an appropriate managed identity provider
- Role-based access control
- Organisation-level data isolation
- Secure session management
- HTTPS
- Secure secret management
- Audit logging

### 3.9 Desktop application

- Tauri
- Rust
- Existing compatible desktop framework where justified

Desktop packaging is optional for the initial hosted demonstration.

### 3.10 Infrastructure and deployment

- Linux
- Ubuntu LTS or equivalent supported distribution
- Docker
- Docker Compose
- Coolify
- Cloudflare
- DigitalOcean or equivalent cloud infrastructure
- Reverse proxy
- TLS certificates
- Persistent storage volumes
- Automated backups

### 3.11 Development and version control

- Git
- GitHub
- GitHub Actions
- Python virtual environments
- Node.js LTS
- npm, pnpm or the existing package manager
- Dependency lockfiles
- Environment configuration
- Pre-commit hooks where appropriate

### 3.12 Monitoring and observability

- Prometheus
- Grafana
- Sentry
- Uptime Kuma
- Structured application logging
- OpenTelemetry where appropriate
- Infrastructure health monitoring

### 3.13 Testing and security scanning

- Pytest
- Vitest
- Playwright
- Ruff
- ESLint
- TypeScript compiler
- Trivy
- Gitleaks
- Dependency vulnerability scanning
- Accessibility testing tools

Verify these technologies against the actual master specification.

Distinguish mandatory technologies, optional technologies, approved alternatives and deferred production infrastructure.

## 4. COMPLETE SOFTWARE INVENTORY

Generate a complete inventory of the actual software used by AtlasIQ.

Inspect:

- package.json
- JavaScript dependency lockfiles
- requirements.txt
- pyproject.toml
- Python dependency lockfiles
- Dockerfiles
- Docker Compose configurations
- CI/CD workflows
- Database migration files
- Environment configuration templates
- Infrastructure configuration
- Runtime processes
- Running containers
- Installed database extensions
- Network services
- Application imports
- SDK usage
- External integration adapters

For every identified software component, document:

- Software name
- Installed version
- Expected version or supported version range
- Architectural responsibility
- Installation status
- Configuration status
- Runtime status
- Actual application usage
- Compatibility
- Licensing considerations
- Security considerations
- Required corrective action

Use the following matrix:

| Software | Expected role | Installed version | Installed | Configured | Running | Integrated | Tested | Status |
|---|---|---|---|---|---|---|---|---|

Supported statuses:

- VERIFIED
- PARTIALLY IMPLEMENTED
- INSTALLED BUT UNUSED
- MISCONFIGURED
- MISSING
- INCOMPATIBLE
- APPROVED ALTERNATIVE
- OPTIONAL
- DEFERRED
- BLOCKED
- UNVERIFIED

Do not classify a software component as VERIFIED unless its intended functionality has been demonstrated.

## 5. REPOSITORY ARCHITECTURE AUDIT

Inspect the complete AtlasIQ repository.

Determine whether the application follows a maintainable modular architecture.

Verify separation between:

- Frontend applications
- Backend API
- Business logic
- Database models
- Database repositories
- Intelligence ingestion
- External integrations
- Geospatial processing
- Operational intelligence
- AI orchestration
- Agent tools
- Background workers
- Workflow automation
- Authentication
- Infrastructure configuration
- Automated tests
- Documentation

Identify:

- Duplicate implementations
- Dead code
- Unused dependencies
- Obsolete services
- Circular dependencies
- Hardcoded configuration
- Unnecessary architectural complexity
- Business logic embedded directly in frontend components
- Business logic embedded directly in API route handlers
- Unmaintainable service boundaries
- Missing abstractions
- Inconsistent data models

AtlasIQ should initially operate as a modular monolith with independently executable background workers.

Do not introduce unnecessary microservices, Kubernetes clusters or distributed infrastructure before there is a demonstrated requirement.

Produce an architecture diagram reflecting the actual implementation, not merely the proposed architecture.

## 6. BACKEND API AUDIT

Verify that the backend is genuinely implemented and operational.

Inspect the FastAPI application or approved equivalent.

Verify:

- Application startup
- Application shutdown
- Configuration loading
- API routing
- API versioning
- Request validation
- Response validation
- Error handling
- Exception management
- Database connection management
- Authentication middleware
- Authorisation middleware
- CORS configuration
- Rate limiting where appropriate
- Pagination
- Filtering
- Search
- Structured logging
- Health endpoints
- Readiness endpoints
- API documentation

Inspect the OpenAPI specification.

Verify that frontend requests correspond to actual backend endpoints.

Required API domains include:

- Authentication
- Users
- Organisations
- Workspaces
- Intelligence events
- Data sources
- Geographic assets
- Mining sites
- Suppliers
- Shipments
- Transport corridors
- Operational dependencies
- Critical resources
- Inventory records
- Consumption records
- Forecasts
- Financial scenarios
- AI agents
- Investigations
- Workflow definitions
- Workflow executions
- Incidents
- Contingencies
- Notifications
- Executive briefings
- Reports
- Integrations
- System health
- Audit records

For every endpoint, determine:

- Whether it exists
- Whether it is accessible
- Whether authentication is enforced
- Whether permissions are enforced
- Whether inputs are validated
- Whether outputs are correctly structured
- Whether it retrieves or modifies persistent records
- Whether it returns hardcoded data
- Whether it is covered by automated tests

A successful HTTP response containing static placeholder data does not establish a functional backend.

## 7. DATABASE INFRASTRUCTURE AUDIT

### 7.1 PostgreSQL

Verify that PostgreSQL is genuinely operating as the primary persistent database.

Inspect:

- Database server version
- Connection configuration
- Database authentication
- Connection pooling
- Database schemas
- Table definitions
- Primary keys
- Foreign keys
- Unique constraints
- Check constraints
- Indexes
- Transaction handling
- Query performance
- Database permissions
- Organisation isolation
- Migration history
- Backup configuration

Confirm that operational records are actually written to PostgreSQL.

Test whether records survive:

- Browser refresh
- Backend restart
- Worker restart
- Container restart
- Application redeployment

Perform restart and recovery tests only in an authorised development or staging environment.

Identify any functionality relying on temporary in-memory storage, local JSON files, browser local storage or hardcoded records where persistent database storage is required.

### 7.2 PostGIS

Verify that PostGIS is installed, enabled and genuinely used.

Inspect:

- Installed extension version
- Geometry columns
- Geography columns
- Spatial reference systems
- Spatial indexes
- Coordinate validation
- Spatial query implementations

Test:

- Point-in-polygon queries
- Route intersections
- Distance calculations
- Geographic proximity
- Hazard exposure
- Regional filtering
- Infrastructure corridor intersections

Verify that geographic risk calculations originate from actual spatial relationships.

Do not accept visually overlapping map markers as proof of geospatial analysis.

### 7.3 pgvector

Verify that pgvector is installed and configured where semantic retrieval is implemented.

Inspect:

- Vector columns
- Embedding dimensions
- Embedding generation
- Vector indexes
- Similarity search
- Document metadata
- Source provenance
- Organisation isolation

Test whether the AI can retrieve relevant authorised documents and records using semantic search.

Ensure that retrieved evidence remains associated with its original source.

### 7.4 Redis

Verify that Redis is genuinely being used for its intended responsibilities.

Inspect:

- Connectivity
- Authentication
- Network exposure
- Cache configuration
- Expiration policies
- Task queue integration
- Temporary execution state
- Memory limits
- Eviction policies

Test whether Celery workers can receive and process queued tasks.

Verify that Redis is not incorrectly being used as the sole persistent database for critical operational records.

### 7.5 Database migrations

Verify that Alembic or an approved equivalent manages database schema evolution.

Test:

- Initial database creation
- Migration execution
- Migration consistency
- Schema version tracking
- Migration failure handling
- Recovery procedures

Do not perform destructive migrations against production data.

## 8. GLOBAL INTELLIGENCE ENGINE AUDIT

Verify that the original AtlasIQ global intelligence system remains functional.

Inspect ingestion capabilities for:

- Weather
- News
- Geopolitics
- Natural hazards
- Infrastructure
- Road disruptions
- Maritime intelligence
- Aviation intelligence
- Energy infrastructure
- Mining intelligence
- Supply chain intelligence
- Customer operational data

For every implemented intelligence source, verify:

- Provider identity
- API endpoint
- Authentication requirements
- Data format
- Geographic coverage
- Commercial licensing
- Refresh interval
- Rate limits
- Data quality
- Error handling
- Retry behaviour
- Source attribution
- Last successful retrieval

Verify that retrieved information is:

1. Collected from an actual configured source.
2. Validated.
3. Normalised.
4. Deduplicated.
5. Geographically enriched where possible.
6. Persisted.
7. Classified.
8. Evaluated for operational relevance.
9. Delivered to the frontend.

Inspect actual ingestion records and timestamps.

Do not accept static sample JSON files as evidence of live intelligence ingestion.

Synthetic fixtures are permitted for testing and demonstrations when clearly labelled.

## 9. EXTERNAL DATA INTEGRATION AUDIT

Verify the status of proposed AtlasIQ intelligence providers.

Potential providers include:

- Open-Meteo
- Australian Bureau of Meteorology
- NOAA
- NASA FIRMS
- USGS
- GDELT
- Copernicus
- Main Roads WA
- Official government infrastructure feeds
- Licensed maritime AIS providers
- Authorised aviation ADS-B providers
- Customer fleet telematics systems
- Customer ERP systems
- Customer inventory systems
- Customer supplier records
- Authorised document repositories
- Configured AI model providers

These are potential providers, not a claim that all integrations have been purchased, configured or implemented.

For each provider, classify:

- Connected and verified
- Configured but untested
- Implemented but awaiting credentials
- Awaiting commercial subscription
- Unavailable in target geography
- Restricted by licensing
- Not implemented
- Intentionally deferred

Verify provider terms and commercial usage rights before enabling production ingestion.

Never invent API availability or imply access to restricted data.

## 10. BACKGROUND WORKER AUDIT

Verify that AtlasIQ genuinely operates independently of the frontend.

Inspect Celery, Celery Beat and Redis integration.

Verify:

- Worker startup
- Task registration
- Scheduled task configuration
- Queue routing
- Task execution
- Task persistence where required
- Task retries
- Retry backoff
- Task timeouts
- Task cancellation
- Duplicate execution prevention
- Failure handling
- Dead-letter or failed-task recovery strategy
- Worker health monitoring
- Execution logging

Required background processing domains:

- Weather ingestion
- News ingestion
- Infrastructure monitoring
- Geopolitical monitoring
- Geographic exposure calculation
- Shipment monitoring
- Inventory monitoring
- Resource continuity recalculation
- Financial exposure recalculation
- AI investigation execution
- Incident generation
- Notification delivery
- Executive briefing generation
- System health monitoring

Perform an actual background execution test.

Close the frontend and verify that configured backend monitoring tasks continue to execute.

Inspect database records and execution logs to confirm that work was completed.

Do not rely on browser polling as the sole mechanism for continuous intelligence monitoring.

## 11. EVENT-DRIVEN ARCHITECTURE AUDIT

Verify that AtlasIQ supports interconnected operational workflows.

Inspect the event architecture.

Potential event types include:

- intelligence.received
- intelligence.normalised
- hazard.detected
- hazard.updated
- route.exposed
- shipment.delayed
- inventory.updated
- resource.threshold_breached
- forecast.recalculated
- financial.exposure_updated
- investigation.started
- agent.task_completed
- incident.created
- contingency.evaluated
- approval.requested
- decision.recorded
- report.generated

Verify:

- Event schemas
- Event identifiers
- Event timestamps
- Correlation identifiers
- Event persistence
- Event processing
- Event deduplication
- Event ordering where required
- Retry behaviour
- Idempotency
- Failure recovery

Trace a single intelligence event through the complete system.

Determine whether the event actually triggers relevant operational calculations and downstream workflows.

Do not accept unrelated backend modules as evidence of an interconnected intelligence system.

## 12. AI ORCHESTRATION AUDIT

Verify that the AtlasIQ AI infrastructure is genuine.

Inspect LangGraph or an approved equivalent orchestration framework.

Verify:

- Graph definitions
- Agent routing
- State management
- Task delegation
- Conditional execution
- Tool registration
- Tool invocation
- Structured outputs
- Investigation persistence
- Error handling
- Retry mechanisms
- Execution tracing
- Human approval checkpoints
- Model configuration
- Model timeout handling
- Token usage monitoring
- Cost monitoring

Determine whether LangGraph is genuinely executing investigation workflows.

Do not classify LangGraph as implemented merely because it appears in the Python dependency list.

### 12.1 Model provider integration

Verify:

- Model provider configuration
- API connectivity
- Secure credential management
- Model availability
- Supported capabilities
- Tool-calling support
- Structured output support
- Timeout handling
- Rate-limit handling
- Cost controls
- Provider error handling

If credentials are missing, verify the integration architecture and clearly classify runtime execution as BLOCKED.

Do not fabricate model responses or claim successful AI execution without evidence.

### 12.2 Agent workforce

Verify the logical implementation of:

Atlas Prime — Central orchestration.

Sentinel — Weather and environmental intelligence.

Vanguard — Geopolitical intelligence.

Navigator — Logistics and transport intelligence.

Supply — Inventory and critical resource intelligence.

Quant — Financial analysis.

Oracle — Predictive analysis.

Resolve — Contingency intelligence.

Auditor — Evidence verification.

For each agent, verify:

- Defined responsibilities
- Available tools
- Input schemas
- Output schemas
- Permissions
- Task execution
- Data access
- Execution history
- Error handling
- Evidence references
- Integration with other agents

These agents may share a common model provider and execution infrastructure.

Do not unnecessarily deploy nine independent model servers.

### 12.3 Agent tool access

Verify that agents can retrieve authorised information from:

- PostgreSQL
- PostGIS
- Intelligence feeds
- Weather forecasts
- Infrastructure records
- Supplier records
- Shipment records
- Inventory records
- Consumption records
- Financial assumptions
- Operational documents
- Historical investigations
- Incident records

Verify that tools enforce permissions and validate inputs.

Do not grant unrestricted database access, arbitrary shell execution or unrestricted access to secrets.

### 12.4 AI evidence verification

Test whether AI-generated conclusions contain:

- Supporting sources
- Relevant timestamps
- Retrieved operational records
- Calculation references
- Assumptions
- Uncertainty
- Missing information
- Verification status

Verify that the system distinguishes facts from model-generated interpretations.

## 13. OPERATIONAL CONTEXT ENGINE AUDIT

Verify the backend capability that connects global intelligence to customer operations.

Test whether AtlasIQ can determine:

- Which customer assets are geographically exposed.
- Which transport corridors intersect an external hazard.
- Which shipments use those corridors.
- Which suppliers are associated with those shipments.
- Which operational sites depend on those suppliers.
- Which critical resources depend on those shipments.
- Which operational processes depend on those resources.

Inspect the underlying relationship models.

Verify that operational relevance is derived from stored customer records and actual spatial analysis.

Do not rely exclusively on AI-generated guesses about which operations may be affected.

## 14. OPERATIONAL DIGITAL TWIN AUDIT

Verify that the operational digital twin has a genuine backend representation.

Inspect data models for:

- Organisations
- Mining sites
- Processing facilities
- Warehouses
- Fuel depots
- Suppliers
- Equipment
- Vehicles
- Shipments
- Transport corridors
- Critical resources
- Production processes
- Infrastructure dependencies

Verify:

- Entity creation
- Entity updates
- Entity relationships
- Relationship persistence
- Dependency traversal
- Upstream dependency analysis
- Downstream dependency analysis
- Risk propagation
- Critical dependency identification

Test whether modifying an operational relationship changes the corresponding dependency analysis.

Do not classify a hardcoded frontend graph as a functional digital twin.

## 15. MINE CONTINUITY ENGINE AUDIT

Verify that the Mine Continuity Engine is implemented as a deterministic backend calculation service.

The AI may interpret and explain calculations, but it must not invent authoritative numerical results.

Verify support for:

- Current inventory
- Consumption rates
- Minimum reserves
- Storage capacity
- Expected replenishment
- Shipment ETA
- Delivery delays
- Alternative replenishment
- Consumption adjustments
- Forecast assumptions
- Scenario comparisons
- Time until reserve breach
- Time until physical depletion
- Potential interruption duration

### 15.1 Mandatory calculation test

Use the following synthetic scenario:

- Available fuel: 96,000 litres
- Hourly consumption: 2,500 litres
- Minimum reserve: 10,000 litres
- Expected replenishment: 48 hours from the starting time

Expected results under constant consumption:

- Time until reserve breach: 34.4 hours
- Time until physical depletion: 38.4 hours
- Potential physical depletion interruption: 9.6 hours

The interruption estimate assumes that operations continue until physical depletion, stop at that point and resume immediately upon sufficient replenishment.

Verify that the backend produces these results within an appropriate numerical tolerance.

### 15.2 Edge-case testing

Test:

- Zero consumption
- Missing consumption data
- Negative inventory
- Inventory already below reserve
- Immediate delivery
- Delivery before depletion
- Delivery after depletion
- Multiple deliveries
- Insufficient replenishment
- Variable consumption
- Unit conversion
- Time-zone handling
- Stale inventory data
- Missing delivery estimates

Verify that invalid inputs are rejected or explicitly handled.

Do not silently convert missing operational information into zero.

## 16. FINANCIAL EXPOSURE ENGINE AUDIT

Verify that financial exposure is calculated through deterministic backend functions.

Inspect support for:

- Potential interruption duration
- Hourly operating losses
- Contribution margin exposure
- Additional operating costs
- Expediting costs
- Alternative supplier costs
- Contingency expenses
- Scenario comparison
- Potential residual exposure
- Sensitivity analysis

### 16.1 Mandatory calculation test

Use the synthetic scenario:

- Potential interruption: 9.6 hours
- Assumed hourly financial exposure: A$25,000

Expected estimated exposure:

A$240,000.

If an alternative supplier costs an incremental A$35,000 and fully prevents the interruption, the illustrative net cost avoidance is A$205,000.

Verify these results using backend calculations.

Ensure assumptions are explicit.

Do not present estimated exposure as realised financial loss.

Do not present potential cost avoidance as guaranteed savings.

Verify that alternative scenarios account for residual exposure and additional costs where applicable.

## 17. CONTINGENCY INTELLIGENCE AUDIT

Verify that AtlasIQ can evaluate operational response alternatives.

Potential alternatives include:

- Waiting for the original shipment
- Rerouting
- Expediting
- Alternative suppliers
- Reduced consumption
- Temporary production adjustments
- Alternative inventory allocation

Inspect:

- Scenario definitions
- Cost calculations
- Timing assumptions
- Resource availability
- Operational constraints
- Supplier verification
- Residual risk
- Evidence references
- Approval requirements

Verify that the system does not invent supplier availability, prices, transport capacity or delivery commitments.

Unknown inputs must be identified explicitly.

Operational decisions must remain subject to authorised human approval.

## 18. INCIDENT MANAGEMENT BACKEND AUDIT

Verify persistent incident management capabilities.

Inspect:

- Incident creation
- Incident identifiers
- Incident severity
- Incident status
- Incident ownership
- Affected assets
- Related intelligence events
- Related investigations
- Forecast history
- Financial exposure history
- Contingency options
- Decision history
- Resolution records

Verify that incident timelines originate from actual recorded system events.

Test whether incident records survive application restarts.

Verify that changes to incident severity and status are auditable.

## 19. WORKFLOW AUTOMATION AUDIT

Verify that the visual workflow builder is connected to a genuine execution engine.

Inspect:

- Workflow definitions
- Workflow versioning
- Trigger definitions
- Conditional logic
- Node configuration
- Task execution
- Workflow state
- Execution history
- Failure handling
- Retry behaviour
- Human approval
- Notification delivery

Test an actual workflow containing:

1. Scheduled or event-driven trigger.
2. Intelligence retrieval.
3. Geographic exposure calculation.
4. Operational dependency analysis.
5. Continuity calculation.
6. Financial calculation.
7. AI investigation.
8. Evidence verification.
9. Incident creation.
10. Human approval request.

Verify that every completed workflow step has a corresponding execution record.

Do not accept animated workflow nodes as evidence of actual execution.

## 20. REAL-TIME COMMUNICATION AUDIT

Verify that real-time frontend updates originate from actual backend events.

Inspect:

- WebSocket endpoints
- SSE endpoints where applicable
- Authentication
- Organisation isolation
- Subscription management
- Connection lifecycle
- Heartbeats where appropriate
- Reconnection
- Event delivery
- Event ordering
- Duplicate event handling
- Stale data handling

Test whether:

- New intelligence appears in the frontend.
- Agent execution status updates.
- Incident status updates.
- Workflow execution updates.
- Resource forecasts update.
- Financial exposure updates.
- Data source failures become visible.

Disconnect the real-time connection in a controlled test.

Verify that the application accurately communicates its disconnected or stale state.

Do not allow fake activity streams or artificial status changes to substitute for backend events.

## 21. FRONTEND SOFTWARE INTEGRATION AUDIT

Although this is primarily a backend audit, verify that the frontend software is genuinely connected to the backend.

Inspect the actual usage of:

- React
- TypeScript
- Vite
- TanStack Query
- Zustand
- MapLibre
- deck.gl
- Apache ECharts
- React Flow
- Dockview

Determine whether:

- API requests retrieve backend records.
- Application state is managed appropriately.
- Server data is cached correctly.
- Maps render actual geographic records.
- Charts render actual analytical outputs.
- Workflow graphs represent actual workflow definitions.
- Dependency graphs represent actual stored relationships.
- Workspace preferences persist.
- Errors are handled correctly.

Identify libraries that are installed but not used.

Identify unnecessary duplicate libraries.

Do not replace compatible existing software solely because it differs from the suggested stack.

## 22. AUTHENTICATION AND SECURITY AUDIT

Verify the actual security architecture.

Inspect:

- Authentication provider
- Password handling where applicable
- Token validation
- Session management
- Token expiration
- Refresh token handling
- Logout
- Role-based access control
- Organisation isolation
- Permission enforcement
- API authorisation
- Database access controls
- Secret management
- HTTPS configuration
- CORS configuration
- Rate limiting
- Input validation
- SQL injection prevention
- Cross-site scripting prevention
- Cross-site request forgery protections where applicable
- Server-side request forgery protections
- File upload validation
- Audit logging

### 22.1 Organisation isolation

Create two isolated test organisations in a controlled environment.

Verify that a user from Organisation A cannot retrieve or modify Organisation B's:

- Mining sites
- Suppliers
- Shipments
- Inventory
- Financial records
- Incidents
- Investigations
- Documents
- Workflows
- Reports

Test direct API requests rather than relying exclusively on frontend navigation restrictions.

### 22.2 Secret scanning

Run appropriate secret-scanning tools.

Inspect:

- Source code
- Git history where authorised
- Configuration files
- Environment files
- Docker images
- Frontend bundles
- Browser network responses
- Application logs

Use Gitleaks or an approved equivalent.

Do not print discovered secrets in the audit report.

Document affected locations and required remediation without exposing credential values.

### 22.3 Dependency security

Run appropriate vulnerability scanning.

Use:

- Trivy
- npm audit or equivalent
- Python dependency vulnerability scanning
- Container image scanning

Identify:

- Critical vulnerabilities
- High-severity vulnerabilities
- Unsupported dependencies
- Insecure configurations
- Unnecessary network exposure

Do not automatically upgrade major dependency versions without compatibility testing.

## 23. DOCKER AND CONTAINER INFRASTRUCTURE AUDIT

Verify that the application can be deployed consistently using containers.

Inspect:

- Frontend Dockerfile
- Backend Dockerfile
- Worker Dockerfile or shared backend image
- Docker Compose configuration
- Container build process
- Environment configuration
- Container networking
- Persistent volumes
- Health checks
- Restart policies
- Resource limits
- Container permissions
- Dependency startup ordering

Expected deployment components may include:

- Web frontend
- Backend API
- Celery worker
- Celery Beat scheduler
- PostgreSQL with required extensions
- Redis
- Reverse proxy
- Monitoring services

Verify that every required service starts successfully.

Inspect container logs.

Verify that PostgreSQL and Redis are not unnecessarily exposed to the public internet.

Verify that persistent operational records survive container recreation.

Perform clean-environment deployment testing where possible.

Do not delete existing production volumes.

## 24. CLOUD DEPLOYMENT AUDIT

Verify whether AtlasIQ is actually hosted online or merely prepared for deployment.

Inspect:

- Hosting provider
- Server configuration
- Operating system
- Available CPU
- Available memory
- Available disk space
- Firewall configuration
- Reverse proxy
- TLS certificates
- DNS records
- Deployment configuration
- Coolify configuration where applicable
- Container status
- Backup configuration
- Monitoring configuration

Proposed domain architecture:

- atlasiqco.com — Corporate website
- app.atlasiqco.com — Intelligence platform
- api.atlasiqco.com — Backend API
- demo.atlasiqco.com — Demonstration environment
- docs.atlasiqco.com — Documentation
- status.atlasiqco.com — System status

Verify actual configured domains and ownership before making changes.

Distinguish:

- Local development ready
- Container deployment ready
- Staging deployed
- Demonstration deployed
- Production deployed
- Production verified

Do not claim the application is deployed merely because Docker configuration exists.

Do not purchase hosting, change DNS records or alter production infrastructure without authorisation.

## 25. CI/CD AND GITHUB AUDIT

Inspect the GitHub repository and deployment workflows.

Verify:

- Repository structure
- Branch organisation
- Commit history
- Dependency lockfiles
- Build scripts
- Test scripts
- GitHub Actions workflows
- Automated frontend builds
- Automated backend tests
- Automated security scans
- Container image builds
- Deployment configuration
- Environment separation
- Rollback strategy

Verify that CI workflows genuinely execute.

Inspect actual workflow results where access is available.

Do not classify a GitHub Actions workflow as operational merely because its YAML file exists.

Identify uncommitted changes and configuration drift.

Do not push changes to protected branches without appropriate authorisation.

## 26. OBSERVABILITY AND SYSTEM MONITORING AUDIT

Verify that AtlasIQ can be monitored as an operational system.

Inspect:

- Structured application logs
- API request logs
- Error logs
- Database health
- Worker health
- Queue depth
- Task execution duration
- Data ingestion success rate
- Data ingestion failures
- AI execution duration
- AI token consumption
- AI cost estimates
- External API failures
- Memory usage
- CPU usage
- Disk usage
- Application availability

Verify the actual status of:

- Prometheus
- Grafana
- Sentry
- Uptime Kuma
- OpenTelemetry where applicable

These technologies may be deferred for the initial demonstration if appropriate alternative monitoring exists.

Do not deploy unnecessary monitoring infrastructure solely to satisfy a dependency checklist.

Verify that critical failures can be detected and diagnosed.

## 27. BACKUP AND DISASTER RECOVERY AUDIT

Verify that persistent operational information can be recovered.

Inspect:

- PostgreSQL backup configuration
- Backup frequency
- Backup retention
- Backup encryption
- Off-server backup storage
- Object storage backup configuration
- Configuration backup
- Recovery documentation

Perform a controlled restoration test into an isolated environment.

Verify:

- Database integrity
- Record completeness
- Relationship integrity
- Application compatibility
- Restoration duration

Do not classify backups as verified until a restoration has been successfully tested.

Never overwrite production records during recovery testing.

## 28. PERFORMANCE AND SCALABILITY AUDIT

Measure actual system performance.

Inspect:

- Backend startup time
- API response latency
- Database query performance
- Spatial query performance
- Background task execution
- Intelligence ingestion throughput
- AI investigation latency
- Queue backlog
- Concurrent user handling
- Memory consumption
- CPU consumption
- Database connection usage
- External API request volume

Record:

- Testing environment
- Hardware configuration
- Dataset size
- Number of concurrent requests
- Test duration
- Measurement methodology
- Actual observed results

Identify bottlenecks.

Check for:

- N+1 database queries
- Missing indexes
- Excessive polling
- Unnecessary AI calls
- Blocking operations
- Duplicate ingestion
- Unbounded queues
- Excessive memory consumption
- Inefficient spatial queries
- Oversized API responses

Do not fabricate benchmark results.

Do not claim enterprise-scale performance without appropriate load testing.

## 29. AI COST AND RESOURCE EFFICIENCY AUDIT

Verify that the architecture is financially sustainable.

Inspect:

- Model selection
- Token consumption
- Prompt size
- Context retrieval
- Repeated AI requests
- Agent execution frequency
- Scheduled AI tasks
- Investigation costs
- External API usage
- Data storage costs
- Cloud resource consumption

Verify that deterministic software handles:

- Data ingestion
- Geographic calculations
- Inventory calculations
- Financial arithmetic
- Threshold checks
- Scheduled monitoring
- Basic event classification where appropriate

AI should be used where it provides meaningful analytical value.

Do not continuously run expensive AI models simply to make the platform appear active.

Verify that cost controls, timeouts and execution limits are configurable.

Report actual measured costs where available and clearly distinguish estimates.

## 30. AUTOMATED TESTING AUDIT

Inspect and execute the available test suites.

Verify:

- Pytest backend tests
- Vitest frontend tests
- Playwright end-to-end tests
- Database integration tests
- API integration tests
- Geospatial calculation tests
- Continuity calculation tests
- Financial calculation tests
- AI tool execution tests
- Workflow execution tests
- Authentication tests
- Organisation isolation tests
- Security tests
- Container startup tests

Record:

- Total tests discovered
- Tests executed
- Tests passed
- Tests failed
- Tests skipped
- Tests blocked
- Coverage where available
- Failure reasons

Do not delete tests, weaken assertions or mock away critical integrations merely to obtain passing results.

Distinguish unit tests using mocks from integration tests using actual infrastructure.

Create additional tests for uncovered critical functionality where practical.

## 31. FAILURE AND RECOVERY TESTING

In an isolated environment, test system behaviour when:

- PostgreSQL becomes unavailable.
- Redis becomes unavailable.
- A background worker stops.
- An external intelligence provider fails.
- An external API returns invalid data.
- An AI provider times out.
- An AI provider reaches its rate limit.
- A WebSocket connection disconnects.
- A scheduled task fails.
- A database transaction fails.
- A duplicate intelligence event arrives.
- An operational record contains missing data.
- An inventory forecast cannot be calculated.
- A workflow execution is interrupted.

Verify that the system:

- Communicates the failure.
- Preserves existing records.
- Avoids corrupting data.
- Retries safely where appropriate.
- Records the failure.
- Recovers when the dependency becomes available.

Do not perform destructive failure testing against production infrastructure.

## 32. COMPLETE END-TO-END SYSTEM VERIFICATION

Execute a complete AtlasIQ operational intelligence scenario using clearly labelled synthetic customer data.

### Scenario

A severe weather event potentially affects a transport corridor used by an incoming fuel shipment for a fictional West African gold mine.

### Required verification sequence

1. A configured external intelligence source retrieves a weather record.
2. The intelligence ingestion service validates the record.
3. The normalisation service converts it into the AtlasIQ event schema.
4. The event is persisted in PostgreSQL.
5. PostGIS evaluates the geographic relationship between the hazard and the transport corridor.
6. The operational context engine identifies the affected shipment.
7. The dependency engine identifies the associated supplier.
8. The dependency engine identifies the affected mining operation.
9. The resource engine retrieves inventory and consumption records.
10. The continuity engine calculates reserve breach and depletion forecasts.
11. The financial engine calculates estimated exposure.
12. A background worker initiates an investigation.
13. Atlas Prime orchestrates the relevant AI tasks.
14. Agents retrieve authorised operational data.
15. Agents execute appropriate tools.
16. Resolve evaluates contingency scenarios.
17. Auditor verifies evidence and assumptions.
18. The incident engine creates or updates a persistent incident.
19. The real-time communication layer delivers the update.
20. The frontend displays the incident and supporting analysis.
21. An authorised user reviews the available options.
22. A decision is recorded.
23. An executive briefing is generated.
24. The entire investigation remains available after application restart.

Use a correlation identifier to trace the scenario across the entire system.

Capture actual evidence from:

- API requests
- Database records
- Worker logs
- Agent execution records
- Calculation outputs
- Event records
- Incident records
- Frontend screenshots

Identify the exact stage where the workflow fails if it cannot be completed.

If an external provider or AI model is unavailable, use a clearly labelled test fixture to verify downstream behaviour, but do not classify the missing live integration as verified.

## 33. SOFTWARE COMPLIANCE SCORING

Calculate separate scores for:

1. Approved technology stack compliance.
2. Backend functionality.
3. Infrastructure readiness.
4. Security readiness.
5. Demonstration readiness.

Use the following weighted backend assessment:

| Category | Weight |
|---|---:|
| Technology stack compliance | 10% |
| Backend API | 10% |
| Database infrastructure | 10% |
| Intelligence ingestion | 10% |
| Background processing | 8% |
| AI orchestration | 10% |
| Operational intelligence engines | 12% |
| Real-time communication | 5% |
| Security and organisation isolation | 10% |
| Cloud and container infrastructure | 5% |
| Automated testing | 5% |
| Monitoring and recovery | 5% |

Total: 100%.

Score requirements as follows:

- 100% — Fully implemented and independently verified.
- 75% — Implemented with minor defects.
- 50% — Partially implemented.
- 25% — Installed, configured or visually represented without complete functional verification.
- 0% — Missing, broken or unverified.

Document approved alternatives and optional technologies separately.

Do not penalise an appropriate approved alternative solely because it uses a different software package.

Do not silently exclude missing mandatory functionality.

A high aggregate score must not override critical security failures, incorrect calculations or a broken demonstration workflow.

## 34. ARCHITECTURAL DEVIATION REGISTER

Document every deviation from the Master Technology Stack.

Use the following structure:

| Expected technology | Actual technology | Reason for deviation | Functional equivalence | Risks | Recommendation |
|---|---|---|---|---|---|

Classify deviations as:

- Justified improvement
- Compatible alternative
- Temporary implementation
- Technical debt
- Unnecessary duplication
- Architectural defect
- Unresolved decision

Do not replace software automatically if the existing implementation is stable, secure and functionally equivalent.

Recommend changes based on engineering evidence.

## 35. DEFECT CLASSIFICATION

### P0 — Critical

Examples:

- Backend fails to start.
- Persistent database is unavailable.
- Operational calculations are incorrect.
- Customer data is not isolated.
- Credentials are exposed.
- AI execution is fabricated.
- Live intelligence is fabricated.
- Core operational workflow is broken.
- Data is corrupted or lost.
- Unauthorised operational actions are possible.

### P1 — High

Examples:

- Required software is missing.
- Required backend services are incomplete.
- Background monitoring does not operate.
- AI agents cannot retrieve authorised data.
- Major integration failures.
- Broken workflow execution.
- Missing database migrations.
- Significant performance bottlenecks.
- Missing critical audit records.

### P2 — Medium

Examples:

- Incomplete observability.
- Insufficient automated test coverage.
- Inefficient queries.
- Inconsistent API schemas.
- Missing secondary integrations.
- Incomplete error handling.
- Unnecessary dependencies.

### P3 — Low

Examples:

- Documentation gaps.
- Minor configuration improvements.
- Naming inconsistencies.
- Non-critical code quality issues.

Prioritise defects according to operational impact.

## 36. REQUIRED AUDIT DELIVERABLES

Create the following reports.

### ATLASIQ_BACKEND_COMPLIANCE_REPORT.md

Include:

- Executive summary
- Actual backend architecture
- Technology stack compliance score
- Backend functionality score
- Infrastructure readiness score
- Security readiness score
- Demonstration readiness score
- Verified capabilities
- Missing capabilities
- Architectural deviations
- Critical defects
- Remaining blockers
- Final readiness verdict

### ATLASIQ_SOFTWARE_INVENTORY.md

Include:

- Complete software inventory
- Installed versions
- Expected architectural responsibilities
- Runtime status
- Actual usage
- Integration status
- Testing status
- Licensing considerations
- Security findings
- Unused dependencies
- Missing dependencies
- Approved alternatives

### ATLASIQ_BACKEND_ARCHITECTURE.md

Include:

- Actual repository structure
- Actual service boundaries
- Actual database architecture
- Actual AI orchestration architecture
- Actual event architecture
- Actual deployment architecture
- Mermaid architecture diagrams
- Data flow diagrams
- Identified architectural limitations

### ATLASIQ_API_VERIFICATION.md

Include:

- API endpoint inventory
- Authentication requirements
- Request and response verification
- Database integration
- Error handling
- Test evidence
- Missing endpoints

### ATLASIQ_DATABASE_VERIFICATION.md

Include:

- Database server status
- Installed extensions
- Schema inventory
- Migration status
- Spatial query verification
- Vector retrieval verification
- Persistence tests
- Backup and recovery results
- Data integrity findings

### ATLASIQ_AI_VERIFICATION.md

Include:

- Model provider status
- Agent inventory
- Orchestration verification
- Tool access verification
- Actual execution evidence
- Retrieval verification
- Evidence quality
- Cost controls
- Remaining AI limitations

### ATLASIQ_SECURITY_AUDIT.md

Include:

- Authentication findings
- Authorisation findings
- Organisation isolation results
- Secret scanning results
- Dependency vulnerabilities
- Infrastructure security
- Critical security defects
- Required remediation

Do not include actual secret values.

### ATLASIQ_BACKEND_REMEDIATION_PLAN.md

Include:

- Prioritised defects
- Required software changes
- Required configuration changes
- Affected files
- Missing integrations
- Dependencies
- Proposed implementation approach
- Estimated engineering effort
- Acceptance criteria

### Evidence directory

Store actual audit evidence under:

artifacts/backend-audit/

Include:

- Sanitised execution logs
- Test reports
- API verification results
- Database verification results
- Container health reports
- Security scanning summaries
- Architecture diagrams
- End-to-end workflow evidence

Exclude secrets and unnecessary sensitive customer information.

## 37. REQUIREMENTS TRACEABILITY MATRIX

Create a complete backend requirements traceability matrix.

| Requirement ID | Specification requirement | Expected software | Actual implementation | Verification method | Status | Evidence | Required fix |
|---|---|---|---|---|---|---|---|

Every PASS or VERIFIED result must have supporting evidence.

Every FAIL must have a corrective action.

Every BLOCKED result must identify the missing dependency.

Every DEFERRED requirement must include a justification.

## 38. FINAL READINESS CLASSIFICATION

Classify AtlasIQ using one of the following readiness levels.

### LEVEL 0 — NOT OPERATIONAL

The backend is missing, disconnected or unable to start.

### LEVEL 1 — BASIC PROTOTYPE

Basic backend services exist, but significant functionality relies on placeholders or incomplete integrations.

### LEVEL 2 — FUNCTIONAL DEVELOPMENT SYSTEM

Core backend services, databases and operational calculations function in development.

### LEVEL 3 — DEMONSTRATION READY

The agreed end-to-end demonstration works reliably with clearly identified real and synthetic data.

### LEVEL 4 — CONTROLLED PILOT READY

The platform supports controlled customer use with appropriate security, monitoring, data protection and operational safeguards.

### LEVEL 5 — PRODUCTION READY

Production requirements, security, reliability, recovery, operational performance and deployment have been independently verified.

Do not classify AtlasIQ as production ready based solely on a successful demonstration.

## 39. REMEDIATION PHASE

After completing the initial audit:

1. Preserve the initial findings.
2. Create an appropriate development branch or checkpoint.
3. Resolve P0 defects first.
4. Resolve P1 defects next.
5. Correct unjustified architectural deviations.
6. Configure missing mandatory software.
7. Remove unnecessary duplicate dependencies where safe.
8. Connect disconnected backend services.
9. Complete missing critical API endpoints.
10. Repair database integration.
11. Repair background processing.
12. Repair AI orchestration.
13. Repair real-time communication.
14. Complete critical operational calculation tests.
15. Address security vulnerabilities.
16. Retest the complete application.
17. Rerun the end-to-end demonstration.
18. Generate updated audit reports.
19. Compare initial and final compliance scores.
20. Document remaining limitations.

Perform remediation in an authorised development environment.

Do not make destructive database changes.

Do not purchase external subscriptions.

Do not alter production infrastructure without authorisation.

Do not conceal unresolved defects.

## 40. FINAL EXECUTION DIRECTIVE

Do not provide a generic statement confirming that the backend is complete.

Prove it.

Inspect the actual source code.

Inspect the installed software.

Inspect the running processes.

Inspect the database.

Inspect the background workers.

Inspect the external integrations.

Inspect the AI orchestration.

Inspect the event architecture.

Inspect the operational calculation engines.

Inspect the container infrastructure.

Inspect the cloud deployment configuration.

Inspect authentication and security.

Execute real API requests.

Execute real database queries.

Execute real background tasks.

Execute real geospatial calculations.

Execute real continuity calculations.

Execute real financial calculations.

Execute real AI investigations where credentials are available.

Execute the complete end-to-end operational intelligence workflow.

Produce evidence-based compliance scores.

Identify every missing, incorrect, unused, misconfigured or incomplete software component.

Verify that the original AtlasIQ concept has been preserved.

Verify that the newly agreed mining intelligence capabilities are genuinely integrated.

Resolve critical defects within the authorised development scope.

The objective is not merely to confirm that AtlasIQ contains the correct software packages.

The objective is to establish that AtlasIQ is a properly engineered, interconnected, secure, persistent and operational intelligence platform.

Begin the comprehensive backend and technology stack audit now.