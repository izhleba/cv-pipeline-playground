# CV Pipeline Playground

## Goals

We are building a demo application. The application does three things:

1. It takes a video stream as input.
2. It runs analytics on the video.
3. It produces a report.

### Main value: a configurable processing graph

The pipeline is a set of processing steps. The steps form a graph. A graph here means a set of steps and the links that pass data between them.

You set up the graph in a configuration. You do not need to change code to add, remove, or reorder steps.

### Example and extensibility

- The first example will run in a synthetic test environment. "Synthetic" means we generate the test video and data ourselves.
- The test environment is only an example. The architecture must not depend on it.
- It must be easy to add new steps and new input sources.
- It must be easy to change the graph through configuration.

## Development history

We build the project step by step. We update this section after each step.

1. **Test environment.** Create a synthetic test environment to develop and check the pipeline.
