# Tutorial 4: Campaign Analysis with Pandas and Plotly

Learn how to analyze DropNet simulation campaigns using Python data science tools.

## Prerequisites

- Completed [Tutorial 1](01_first_message.md)
- Python with pandas, plotly, jupyter

```bash
pip install pandas plotly jupyter numpy pyyaml
```

## Exporting Campaign Data

First, run a simulation and export the trace. All examples have an `export_trace()` method:

```python
# From any example
chat.export_trace('/tmp/my_campaign.json')
network.export_data('/tmp/sensor_data.json')
```

Or use the simulator directly:

```python
import json
sim = Simulator(stores, policy='epidemic', trace=True)
counters = sim.run(messages=messages, contacts=contacts, horizon=now+3600)

with open('/tmp/campaign_trace.json', 'w') as f:
    json.dump({
        'counters': dict(counters),
        'trace': sim.trace,
        'deliveries': {name: store.deliveries() for name, store in stores.items()}
    }, f, indent=2)
```

## Analysis Notebook Structure

See `../examples/jupyter/campaign_analysis.ipynb` for a complete notebook. Here's the workflow:

### 1. Load and Explore Data

```python
import json
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

with open('/tmp/campaign_trace.json') as f:
    data = json.load(f)

# Convert trace to DataFrame
trace_df = pd.DataFrame(data['trace'])
trace_df['time_rel'] = trace_df['time'] - trace_df['time'].min()

print(f"Total events: {len(trace_df)}")
print(f"Event types: {trace_df['event'].unique()}")
print(f"Time range: {trace_df['time_rel'].min():.1f}s - {trace_df['time_rel'].max():.1f}s")
```

### 2. Delivery Timeline

```python
# Filter delivery events
deliveries = trace_df[trace_df['event'] == 'transfer_complete']
deliveries = deliveries[deliveries['result'] == 'local_delivery']

# Plot delivery timeline
fig = px.scatter(deliveries, x='time_rel', y='receiver', color='sender',
                 hover_data=['id'], title='Message Deliveries Over Time')
fig.update_layout(xaxis_title='Time (s)', yaxis_title='Receiver')
fig.show()
```

### 3. Contact Utilization

```python
# Contact events
contacts = trace_df[trace_df['event'] == 'contact']

# Budget utilization over time
fig = px.bar(contacts, x='time_rel', y='budget', color='a',
             title='Contact Budgets Over Time')
fig.show()

# Bytes transferred per contact
transfers = trace_df[trace_df['event'] == 'attempt']
contact_bytes = transfers.groupby(['time', 'sender', 'receiver'])['bytes'].sum().reset_index()
fig = px.bar(contact_bytes, x='time', y='bytes', color='sender',
             title='Bytes Transferred Per Contact')
fig.show()
```

### 4. Policy Comparison

Run multiple policies and compare:

```python
policies = ['epidemic', 'direct', 'prophet', 'spray_and_wait', 'bubble_rap']
results = {}

for policy in policies:
    sim = Simulator(stores, policy=policy, loss_seed=42, trace=True)
    counters = sim.run(messages=messages, contacts=contacts, horizon=now+3600)
    results[policy] = dict(counters)

# Compare metrics
comparison = pd.DataFrame(results).T
comparison['delivery_rate'] = (comparison['local_delivery'] + comparison.get('accepted_transfers', 0)) / comparison['generated'] * 100
comparison['overhead_ratio'] = comparison.get('control_bytes', 0) / (comparison.get('attempted_bytes', 1) + 1)

fig = px.bar(comparison.reset_index(), x='index', y=['delivery_rate', 'overhead_ratio'],
             barmode='group', title='Policy Comparison')
fig.show()
```

### 5. Latency Analysis

```python
# Calculate latencies from deliveries
latencies = []
for name, store in stores.items():
    for msg_id, delivery_time, created in store.deliveries():
        latencies.append({
            'node': name,
            'msg_id': msg_id,
            'latency': delivery_time - created
        })

latency_df = pd.DataFrame(latencies)

fig = px.box(latency_df, x='node', y='latency', title='Delivery Latency by Node')
fig.update_layout(yaxis_title='Latency (s)')
fig.show()

# CDF
latency_df = latency_df.sort_values('latency')
latency_df['cdf'] = range(1, len(latency_df)+1) / len(latency_df)
fig = px.line(latency_df, x='latency', y='cdf', color='node', title='Latency CDF')
fig.show()
```

### 6. Network Topology Visualization

```python
import networkx as nx

# Build contact graph
G = nx.Graph()
for _, row in contacts.iterrows():
    G.add_edge(row['a'], row['b'], weight=row.get('budget', 1))

# Plot with plotly
pos = nx.spring_layout(G)
edge_x, edge_y = [], []
for edge in G.edges():
    x0, y0 = pos[edge[0]]
    x1, y1 = pos[edge[1]]
    edge_x.extend([x0, x1, None])
    edge_y.extend([y0, y1, None])

fig = go.Figure()
fig.add_trace(go.Scatter(x=edge_x, y=edge_y, mode='lines', line=dict(width=1, color='#888')))
fig.add_trace(go.Scatter(x=[pos[n][0] for n in G.nodes()], y=[pos[n][1] for n in G.nodes()],
                         mode='markers+text', text=list(G.nodes()), textposition='top center'))
fig.update_layout(title='Contact Network Topology', showlegend=False)
fig.show()
```

## Advanced Analysis

### Delivery Probability Over Time

```python
# For each message, track when it was delivered
msg_deliveries = {}
for name, store in stores.items():
    for msg_id, delivery_time, created in store.deliveries():
        if msg_id not in msg_deliveries:
            msg_deliveries[msg_id] = {'created': created, 'delivered': delivery_time}

# Cumulative delivery rate
all_msgs = set(m.id for m in messages)
delivered_times = [v['delivered'] for v in msg_deliveries.values()]
delivered_times.sort()

times = []
cum_rate = []
for i, t in enumerate(delivered_times):
    times.append(t)
    cum_rate.append((i+1) / len(all_msgs) * 100)

fig = px.line(x=times, y=cum_rate, title='Cumulative Delivery Rate')
fig.update_layout(xaxis_title='Time (s)', yaxis_title='Delivery Rate (%)')
fig.show()
```

### Resource Utilization

```python
# Store utilization over time
# Requires trace with store state - add to simulator if needed
store_events = trace_df[trace_df['event'].isin(['generate', 'transfer_complete'])]

# Messages in queue per node over time (approximate)
# This would need enhanced tracing in the simulator
```

## Statistical Significance

For rigorous comparison, run multiple seeds:

```python
import numpy as np

def run_seed(policy, seed):
    sim = Simulator(stores, policy=policy, loss_seed=seed)
    counters = sim.run(messages=messages, contacts=contacts, horizon=now+3600)
    return counters.get('local_delivery', 0) + counters.get('accepted_transfers', 0)

seeds = range(10)
policy_results = {}

for policy in policies:
    deliveries = [run_seed(policy, s) for s in seeds]
    policy_results[policy] = {
        'mean': np.mean(deliveries),
        'std': np.std(deliveries),
        'ci95': 1.96 * np.std(deliveries) / np.sqrt(len(seeds))
    }

# Plot with error bars
fig = go.Figure()
for policy, stats in policy_results.items():
    fig.add_trace(go.Bar(name=policy, x=[policy], y=[stats['mean']],
                         error_y=dict(type='data', array=[stats['ci95']])))
fig.update_layout(title='Delivery Rate by Policy (95% CI)')
fig.show()
```

## Exporting Reports

```python
# Generate HTML report
import plotly.io as pio

figs = [fig1, fig2, fig3]  # Your figures
html_parts = ['<html><body>']
for fig in figs:
    html_parts.append(pio.to_html(fig, full_html=False, include_plotlyjs='cdn'))
html_parts.append('</body></html>')

with open('/tmp/campaign_report.html', 'w') as f:
    f.write('\n'.join(html_parts))
```

## Next Steps

- [Tutorial 5: Security Setup](05_security_setup.md) - Enable encryption
- See `../examples/jupyter/protocol_debug.ipynb` - Step through protocol
- See `../examples/jupyter/policy_comparison.ipynb` - Statistical comparison