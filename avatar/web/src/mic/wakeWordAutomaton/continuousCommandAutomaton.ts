import { Recorder } from './recorder.js'
import { Dispatcher } from '../../core/dispatcher.js'
import { Message, Envelop } from '../../core/message.js'
import { MicData } from '../input/micData.js'
import { SilenceDetector, VoicePresence } from './silenceDetector.js'
import type { IWakeWordDetector } from './iWakeWordDetector.js'
import { StatefulRecorder, RecorderState } from './statefulRecorder.js'

export class ContinuousCommandAutomaton {
    private static readonly MIN_RECORDING_MS = 1_500
    private static readonly MAX_RECORDING_MS = 15_000
    private static readonly START_BUFFER_SECONDS = 0.17
    private static readonly SILENCE_WINDOW_SECONDS = 1.5

    static create({ wakeWordDetector, dispatcher, baseUrl }: {
        wakeWordDetector: IWakeWordDetector | null,
        dispatcher: Dispatcher,
        baseUrl: string,
    }) {
        const recorder = new Recorder({
            startBufferLength: this.START_BUFFER_SECONDS,
            standbyBufferSeconds: this.START_BUFFER_SECONDS,
            dispatcher,
            baseUrl,
        })
        const silenceDetector = new SilenceDetector({
            decisionWindowSeconds: this.SILENCE_WINDOW_SECONDS,
            timeBetweenReportsInSeconds: 0.5,
            reportingWindowSeconds: 0.1,
            silenceLevel: 0.01,
            dispatcher,
        })
        return new ContinuousCommandAutomaton({
            wakeWordDetector,
            dispatcher,
            silenceDetector,
            statefulRecorder: new StatefulRecorder({ recorder, dispatcher }),
        })
    }

    private openMicRequested = false
    private recordingStartedAt = 0
    private silenceDetector: SilenceDetector
    private wakeWordDetector: IWakeWordDetector | null
    private statefulRecorder: StatefulRecorder
    private dispatcher: Dispatcher
    constructor({
        silenceDetector,
        wakeWordDetector,
        statefulRecorder,
        dispatcher,
    }: {
        silenceDetector: SilenceDetector,
        wakeWordDetector: IWakeWordDetector | null,
        statefulRecorder: StatefulRecorder,
        dispatcher: Dispatcher,
    }) {
        this.silenceDetector = silenceDetector
        this.wakeWordDetector = wakeWordDetector
        this.statefulRecorder = statefulRecorder
        this.dispatcher = dispatcher
        dispatcher.subscribe('OpenMicCommand', async () => {
            this.openMicRequested = true
        })
    }

    async process(micData: MicData): Promise<void> {
        const presence = this.silenceDetector.detect(micData)
        if (this.statefulRecorder.state === RecorderState.Standby) {
            const wakeWord = this.wakeWordDetector?.detect(micData) ?? false
            if (wakeWord || this.openMicRequested) {
                this.openMicRequested = false
                this.recordingStartedAt = micData.micTimestamp
                this.dispatcher.push(new Message('SystemSoundCommand', new Envelop(), { sound_name: 'open' }))
                this.statefulRecorder.setState(RecorderState.Record)
            }
        } else if (this.statefulRecorder.state === RecorderState.Record) {
            const elapsedMs = micData.micTimestamp - this.recordingStartedAt
            const ended = presence === VoicePresence.Silence && elapsedMs >= ContinuousCommandAutomaton.MIN_RECORDING_MS
            if (ended || elapsedMs >= ContinuousCommandAutomaton.MAX_RECORDING_MS) {
                this.dispatcher.push(new Message('SystemSoundCommand', new Envelop(), { sound_name: 'close' }))
                this.statefulRecorder.setState(RecorderState.Commit)
            }
        }
        await this.statefulRecorder.process(micData)
    }
}
