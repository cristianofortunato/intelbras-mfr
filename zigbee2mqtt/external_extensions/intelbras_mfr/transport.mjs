import {ZStackTransport} from './zstack.mjs';
import {EmberTransport} from './ember.mjs';
import {fail} from './common.mjs';

/** Resolve the coordinator backend without exposing adapter internals to the application.
 * Backends preserve queue ordering and expose local acceptance separately from delivery:
 * sendFrame -> {accepted, evidence, detail}; onConfirm ->
 * {sourceEndpoint, transactionId, outcome: confirmed|expired|failed, detail}.
 * onRx -> {source, sourceNwk, aps, metadata?, responseSequence?}.
 * Evidence and metadata are opaque compatibility values for MQTT consumers.
 * A responseSequence requests the ZCL default response; it is not
 * proof of delivery or of any physical operation.
 */
export function resolveTransport(zigbee, logger, callbacks) {
    const controller = zigbee?.zhController;
    const adapter = controller?.adapter;
    if (adapter?.constructor?.name === 'ZStackAdapter')
        return {controller, transport:new ZStackTransport(adapter, logger, callbacks)};
    if (adapter?.constructor?.name === 'EmberAdapter')
        return {controller, transport:new EmberTransport(adapter, logger, callbacks)};
    fail('unsupported coordinator transport; requires ZStackAdapter or experimental EmberAdapter');
}
